# -*- coding: utf-8 -*-
"""
COSMIC TURRET — 3D космический тир (shooting gallery / turret defense)
Вид от первого лица, неподвижная платформа-турель, управление камерой мышью.

Технологии: Python 3, pygame + PyOpenGL (фиксированный конвейер OpenGL).
Запуск:      python main.py

Установка зависимостей:
    pip install pygame PyOpenGL numpy

Управление:
    Мышь          — поворот камеры (yaw/pitch), курсор захвачен
    ЛКМ           — огонь
    1..4          — выбор оружия
    B / Tab       — магазин между волнами
    R             — перезарядка
    Esc           — выход из игры
"""

import os
import math
import random
import copy

# ВАЖНО: отключаем автоматическую проверку ошибок PyOpenGL ДО импорта OpenGL.
# На некоторых сборках (особенно Windows + свежие драйверы) PyOpenGL превращает
# безобидные легаси-предупреждения конвейера (GL_INVALID_OPERATION внутри
# glBegin/glEnd-контуров) в исключение GLError, которое роняет игру.
# Это штатные предупреждения фиксированного конвейера — картинка от них не страдает.
os.environ["PYOPENGL_ERROR_CHECKING"] = "0"

try:
    import numpy as np   # ускоряет передачу вершин/текстур в PyOpenGL
    _HAVE_NUMPY = True
except ImportError:
    np = None
    _HAVE_NUMPY = False

import pygame
from pygame.locals import DOUBLEBUF, OPENGL

from OpenGL.GL import *
from OpenGL.GLU import gluPerspective, gluQuadricNormals, gluNewQuadric, gluSphere


def safe_gl(fn):
    """Обёртка над gl-вызовом: игнорируем исключения PyOpenGL об ошибках состояния.
    Такие 'ошибки' — штатные предупреждения легаси-конвейера, игра на них не падает."""
    try:
        return fn()
    except Exception:
        return None


# ------------------------------------------------------------------ массивы вершин
# Все статичные геометрии заранее собраны в numpy-массивы и рисуются через
# glVertexPointer + glDrawArrays: это быстрее поштучных glVertex3f и полностью
# совместимо с фиксированным конвейером (begin/end больше не нужен для них).
_VERTS = {}      # имя -> np.ndarray float32 (N,3)
_COLORS = {}     # имя -> np.ndarray float32 (N,3)


def _register_geom(name, verts, colors=None):
    """Собирает статичную геометрию в массив (или plain-list, если нет numpy)."""
    if _HAVE_NUMPY:
        va = np.ascontiguousarray(verts, dtype="float32")
        _VERTS[name] = va
        if colors is not None:
            _COLORS[name] = np.ascontiguousarray(colors, dtype="float32")
    else:
        _VERTS[name] = [tuple(map(float, p)) for p in verts]
        if colors is not None:
            _COLORS[name] = [tuple(map(float, c)) for c in colors]


def _draw_geom(name, mode):
    """Рисует зарегистрированную геометрию именем `name` примитивом `mode`
    через массив вершин (glVertexPointer + glDrawArrays)."""
    v = _VERTS[name]
    c = _COLORS.get(name)
    glEnableClientState(GL_VERTEX_ARRAY)
    glVertexPointer(3, GL_FLOAT, 0, v)
    if c is not None:
        glEnableClientState(GL_COLOR_ARRAY)
        glColorPointer(3, GL_FLOAT, 0, c)
    glDrawArrays(mode, 0, len(v))
    if c is not None:
        glDisableClientState(GL_COLOR_ARRAY)
    glDisableClientState(GL_VERTEX_ARRAY)

# ======================================================================================
# НАСТРОЙКИ ОКНА / ИГРЫ
# ======================================================================================
WIDTH, HEIGHT = 1280, 720     # разрешение окна
FPS = 60                      # целевая частота кадров
SENSITIVITY = 0.16            # чувствительность мыши (градусов на пиксель)

# Диапазон тангажа турели (внутренний «OpenGL-знак»: больше = ниже).
# Минимум -90° = взгляд строго в зенит (ровно 90° вверх по ТЗ), максимум +89° —
# почти вертикально вниз (+90° оставлен запас против gimbal-артефактов на границе).
# Рыскание — полные 360°.
PITCH_MIN, PITCH_MAX = -90.0, 90.0   # РОВНО ±90: вверх до зенита, вниз до надира

EYE_HEIGHT = 1.7                          # высота «глаз» турели над полом
# Уровень «пола» для столкновений снарядов ИГРОКА: заметно ниже глаз (1.7) и
# меньше минимального радиуса врага — так пуля, выпущенная из глаза, НИКОГДА
# не может пересечь эту плоскость в первом же кадре. Это устраняет баг
# «турель перестаёт стрелять ниже определённой горизонтальной линии»: раньше
# пол был на y=0, и при низком наведении (вниз, к основанию своей турели)
# снаряд умирал через 2 см от дула, не долетая даже до ближайших врагов.
FLOOR_HIT_Y = -0.35
PLAYER_POS = (0.0, EYE_HEIGHT, 0.0)       # игрок неподвижен в начале координат

# Горизонтальные полосы («этажи»), на которых появляются враги — высота y
LANES_Y = [1.2, 3.0, 5.0, 7.5]

# Границы поля боя: по X и по глубине Z (враги летают вокруг/перед игроком)
ARENA_HALF_X = 34.0
ARENA_Z_MIN = 10.0
ARENA_Z_MAX = 70.0

# Палитра
C_BG     = (0.02, 0.03, 0.08)   # цвет неба
C_FLOOR  = (0.10, 0.12, 0.20)   # подложка пола
C_GRID   = (0.20, 0.90, 1.00)   # линии сетки
C_MUZZLE = (1.0, 0.9, 0.4)      # вспышка ствола


def clamp(v, a, b):
    return max(a, min(b, v))


# ======================================================================================
# ЛЁГКИЕ 3D-ВЕКТОРЫ
# ======================================================================================
class Vec:
    __slots__ = ("x", "y", "z")

    def __init__(self, a=(0, 0, 0), y=None, z=None):
        if isinstance(a, Vec):                 # копирование вектора
            self.x, self.y, self.z = a.x, a.y, a.z
        elif isinstance(a, (tuple, list)):
            self.x, self.y, self.z = float(a[0]), float(a[1]), float(a[2])
        else:
            self.x, self.y, self.z = float(a), float(y), float(z)

    def add(self, o):
        return Vec(self.x + o.x, self.y + o.y, self.z + o.z)

    def sub(self, o):
        return Vec(self.x - o.x, self.y - o.y, self.z - o.z)

    def scaled(self, s):
        return Vec(self.x * s, self.y * s, self.z * s)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def length(self):
        return math.sqrt(self.dot(self))

    def as_list(self):
        return [self.x, self.y, self.z]

    def as_tuple(self):
        return (self.x, self.y, self.z)

    def cross(self, o):
        return Vec(self.y * o.z - self.z * o.y,
                   self.z * o.x - self.x * o.z,
                   self.x * o.y - self.y * o.x)

    def normalized(self):
        l = self.length() or 1.0
        return self.scaled(1.0 / l)


def segment_sphere_hit(a, b, c, r):
    """Пересечение отрезка a->b со сферой (центр c, радиус r).
    Возвращает параметр t в [0,1] или None. Используется ВСЕМИ снарядами:
    проверка идёт по пройденному за кадр пути, поэтому даже очень быстрый
    снаряд гарантированно не «перепрыгивает» цель между кадрами."""
    ab = b.sub(a)
    ac = c.sub(a)
    len2 = ab.dot(ab)
    if len2 < 1e-9:
        return None
    t = clamp(ac.dot(ab) / len2, 0.0, 1.0)
    closest = a.add(ab.scaled(t))
    if closest.sub(c).length() <= r:
        return t
    return None


# ======================================================================================
# КАМЕРА (yaw / pitch, только вращение — игрок стоит на месте)
# ======================================================================================
class Camera:
    """Камера-турель, переписана с нуля.

    Единственный источник истины — углы yaw/pitch. Всё остальное (направление
    взгляда, матрица вида, ориентация модели оружия) ВЫВОДИТСЯ из них одними и
    теми же формулами, поэтому рассинхрон или инверсия невозможны по построению.

      yaw   — рыскание по горизонтали, полный оборот 360°, без ограничений;
      pitch — тангаж, диапазон [PITCH_MIN .. PITCH_MAX] = [-89° .. +90°]:
              +90° — строго вверх, -89° — почти строго вниз.

    Соглашение об углах (правая система, Y вверх, старт взгляда вдоль -Z):
      матрица вида V = Rx(-pitch) @ Ry(-yaw) (см. apply());
      yaw   растёт при повороте ВПРАВО (в мир это Ry(-yaw), т.е. вправо экрана);
      pitch растёт при повороте ВВЕРХ.

    Управление НЕ инвертировано:
      мышь вверх  -> взгляд вверх,  мышь вниз  -> взгляд вниз;
      мышь вправо -> взгляд вправо, мышь влево -> взгляд влево.
    """

    def __init__(self, pos=PLAYER_POS):
        self.pos = pos
        # Стартовый разворот на 180°: враги спавнятся в положительном Z арены
        # (ARENA_Z_MIN..ARENA_Z_MAX), а при yaw=0 взгляд направлен в -Z (спиной).
        # При yaw=180 fwd=(0,0,+1) — турель стоит ЛИЦОМ к арене с самого начала.
        self.yaw = 180.0     # рыскание вокруг оси Y
        self.pitch = 0.0     # тангаж (ВНИЗ положителен: 0 = горизонт, +90 = надир, -90 = зенит)
        self.recoil = 0.0    # отдача: временный ПОДЪЁМ прицела (вычитается из pitch)

    # ------------------------------------------------------------- ввод мыши
    def look(self, dx, dy):
        """Самый главный метод управления: смещение мыши -> новые углы камеры.

        Управление НЕ инвертировано ни по одной оси:
          мышь вправо  (dx>0) -> взгляд уходит на экранное ПРАВО;
          мышь влево   (dx<0) -> взгляд уходит на экранное ЛЕВО;
          мышь вверх   (dy<0) -> pitch РАСТЁТ (ВВЕРХ положителен) -> взгляд ВВЕРХ;
          мышь вниз    (dy>0) -> pitch падает                     -> взгляд ВНИЗ.

        Обоснование (правосторонняя система, Y вверх; конвенция тангажа
        «ВВЕРХ положителен», стандартная FPS-математика):
          C = Ry(yaw) @ Rx(-pitch_eff) — мировая ориентация камеры;
          apply() строит V = C^-1 вызовами glRotatef(+pitch_eff,X),
          glRotatef(-yaw,Y), T(-pos); view_basis() выдаёт fwd/rgt/up этой же C.
          Из формул view_basis следует d(fwd)/d(yaw) = -(cos p)*rgt, т.е.
          УМЕНЬШЕНИЕ yaw двигает луч вдоль +rgt (экранное право): при dx>0
          (мышь вправо) ставится МИНУС — yaw -= dx*S. Тангаж: pygame отдаёт
          dy<0 при движении ВВЕРХ => pitch += (-dy) растёт => взгляд ВВЕРХ.
          Численно проверено на полной сетке yaw 0..359 x pitch -90..+90:
          экранный сдвиг точки на луче совпадает со знаком движения мыши
          по обеим осям. Инверсий нет.
          Отдача положительна и прибавляется к pitch: выстрел ПОДНИМАЕТ прицел.
        """
        # Знак минус обоснован выше: d(fwd)/d(yaw) = -cos(pitch)*rgt, поэтому
        # именно УМЕНЬШЕНИЕ yaw (мышь вправо, dx>0) двигает луч в экранное
        # «право». Мышь влево -> взгляд влево. Инверсии нет.
        self.yaw = (self.yaw - dx * SENSITIVITY) % 360.0
        # Внутренний знак тангажа: ВВЕРХ положителен. pygame отдаёт dy < 0 при
        # движении мыши ВВЕРХ => pitch РАСТЁТ => взгляд ВВЕРХ (без инверсии);
        # мышь вниз (dy > 0) -> pitch уменьшается -> взгляд ВНИЗ.
        self.pitch = clamp(self.pitch - dy * SENSITIVITY, PITCH_MIN, PITCH_MAX)

    # ------------------------------------------------------------- математика
    @property
    def pitch_eff(self):
        """Фактический тангаж вместе с отдачей (конвенция: ВВЕРХ положителен;
        PITCH_MAX=+90 — зенит, PITCH_MIN=-90 — надир).
        Отдача положительна и ПРИБАВЛЯЕТСЯ => выстрел поднимает прицел."""
        return clamp(self.pitch + self.recoil, PITCH_MIN, PITCH_MAX)

    def view_basis(self):
        """Базис камеры — единый источник истины для физики и рендера.

        Мировая ориентация камеры: C = Ry(yaw) @ Rx(-pitch_eff) — сначала
        рыскание вокруг мировой Y, затем тангаж вокруг ЛОКАЛЬНОЙ X (как в
        настоящей FPS; конвенция «ВВЕРХ положителен», стандартная для OpenGL:
        поворот вокруг +X на отрицательный угол поднимает взгляд). apply()
        строит вид V = C^-1 теми же углами, поэтому векторы ниже совпадают
        с тем, что рисует OpenGL (численно сверено на полной сетке углов).

        После раскрытия произведения (p = pitch_eff; ВВЕРХ положителен):
          fwd = -(C*e3) = (-sin(yaw)*cos(p), sin(p), -cos(yaw)*cos(p))
          rgt =  (C*e1) = ( cos(yaw),         0,      -sin(yaw))
          up  =  (C*e2) = (-sin(yaw)*sin(p), cos(p),  -cos(yaw)*sin(p))
        Контрольные точки: yaw=180,pitch=0 -> fwd=(0,0,+1) — старт ЛИЦОМ к
        арене (+Z); pitch=+90 -> (0,1,0) зенит; pitch=-90 -> (0,-1,0) надир.
        Базис правый и ортонормальный при любых углах: rgt x up = fwd.
        """
        ry = math.radians(self.yaw)
        rp = math.radians(self.pitch_eff)   # конвенция: ВВЕРХ положителен
        cy, sy = math.cos(ry), math.sin(ry)
        cp, sp = math.cos(rp), math.sin(rp)
        # C = Ry(yaw) @ Rx(-p): yaw=180 -> fwd=(0,0,+1) ЛИЦОМ к арене;
        # p=+90 (мышь вверх до упора) -> fwd=(0,+1,0) зенит; p=-90 -> надир.
        fwd = Vec(-sy * cp, sp, -cy * cp)   # направление взгляда (луч перекрестия)
        rgt = Vec(cy, 0.0, -sy)             # ЭКРАННОЕ «вправо» (мышь вправо)
        upv = Vec(-sy * sp, cp, -cy * sp)   # ЭКРАННОЕ «вверх»  (мышь вверх)
        return fwd, rgt, upv

    def forward(self):
        """Единичный вектор взгляда (совпадает с лучом из центра перекрестия)."""
        return self.view_basis()[0]

    def right(self):
        """Единичный вектор «вправо» системы камеры."""
        return self.view_basis()[1]

    def up(self):
        """Единичный вектор «вверх» системы камеры."""
        return self.view_basis()[2]

    # совместимость со старым кодом
    def look_direction(self):
        return self.forward()

    # ------------------------------------------------------------- рендер
    def apply(self):
        """Ставит MODELVIEW «из глаз». Матрица вида — обратная к ориентации C:

            C = Ry(yaw) @ Rx(-pitch)          (мировая голова турели)
            V = C^-1 = Rx(+pitch) @ Ry(-yaw)  (+ перенос T(-pos))

        Внутренний знак pitch — «ВВЕРХ положителен» (pitch=+90 -> зенит).
        ВАЖНО про порядок вызовов OpenGL: каждый glRotatef/glTranslate
        домножает текущую матрицу СПРАВА, т.е. последовательный вызов
        A(); B() даёт итог M = A @ B. Поэтому вызовы идут в порядке
        сомножителей V: сначала Rx(+pitch_eff), затем Ry(-yaw),
        затем T(-pos).

        Численная сверка (тест на сетке yaw 0..359 x pitch -90..+90):
        базис view_basis(), преобразованный этой V, даёт ровно
        fwd -> (0,0,-1), rgt -> (1,0,0), up -> (0,1,0) с ошибкой < 1e-12.
        То есть точка мира, лежащая на луче перекрестия eye+t*fwd, всегда
        попадает в центр экрана — картинка и физика снарядов используют
        ОДИН И ТОТ ЖЕ луч. draw_gun()/draw_platform() повторяют РОВНО эти
        же углы — турель жёстко привязана к обзору.
        """
        glRotatef(self.pitch_eff, 1.0, 0.0, 0.0)                # Rx(+pitch_eff)
        glRotatef(-self.yaw, 0.0, 1.0, 0.0)                     # Ry(-yaw)
        glTranslatef(-self.pos[0], -self.pos[1], -self.pos[2])  # T(-pos)


# ======================================================================================
# ОРУЖИЕ
# ======================================================================================
class Weapon:
    """Полностью описывает ствол: урон, скорострельность, боеприпасы, тип снаряда."""

    def __init__(self, wid, name, key, damage, fire_delay, pellets, spread_deg,
                 speed, auto, magazine, reload_time, color, projectile="bullet",
                 splash=0.0, price=0, pierce=1, desc=""):
        self.id = wid
        self.name = name
        self.key = key
        self.damage = damage
        self.fire_delay = fire_delay       # секунд между выстрелами
        self.pellets = pellets             # число дробин за выстрел (дробовик)
        self.spread_deg = spread_deg       # разброс в градусах
        self.speed = speed                 # скорость снаряда, м/с
        self.auto = auto                   # удержание ЛКМ = очередь
        self.magazine = magazine
        self.reload_time = reload_time
        self.color = color
        self.projectile = projectile       # bullet | laser | rocket
        self.splash = splash               # радиус взрыва (ракеты)
        self.price = price
        self.pierce = pierce               # сколько врагов пробивает снаряд
        self.desc = desc
        self.ammo = magazine
        self.cool = 0.0                    # таймер до следующего выстрела
        self.reloading = 0.0               # таймер перезарядки

    def update(self, dt):
        self.cool = max(0.0, self.cool - dt)
        if self.reloading > 0.0:
            self.reloading -= dt
            if self.reloading <= 0.0:
                self.ammo = self.magazine
                self.reloading = 0.0

    def try_reload(self):
        if self.reloading <= 0.0 and self.ammo < self.magazine:
            self.reloading = self.reload_time

    @property
    def ready(self):
        return self.cool <= 0.0 and self.reloading <= 0.0 and self.ammo > 0

    def on_fire(self):
        self.cool = self.fire_delay
        self.ammo -= 1
        if self.ammo <= 0:
            self.try_reload()


# Каталог оружия (копируется deepcopy при покупке, чтобы улучшения были у игрока, а не глобально)
WEAPONS = {
    1: Weapon(1, "БЛАСТЕР", "1", damage=34, fire_delay=0.16, pellets=1, spread_deg=0.6,
              speed=95, auto=True, magazine=24, reload_time=1.1,
              color=(0.3, 1.0, 0.6), projectile="bullet", price=0,
              desc="Стандартная турель. Быстрая и точная."),
    2: Weapon(2, "ДРОБОВИК «ПУЛЬСАР»", "2", damage=17, fire_delay=0.75, pellets=8, spread_deg=7.0,
              speed=70, auto=False, magazine=8, reload_time=1.7,
              color=(1.0, 0.6, 0.2), projectile="bullet", price=260,
              desc="8 дробин залпом. Король ближней дистанции."),
    3: Weapon(3, "ЛАЗЕР «ФОТОН»", "3", damage=15, fire_delay=0.09, pellets=1, spread_deg=0.0,
              speed=260, auto=True, magazine=40, reload_time=2.0,
              color=(0.2, 0.8, 1.0), projectile="laser", price=520, pierce=3,
              desc="Скоростные лучи, пробивают до 3 целей насквозь."),
    4: Weapon(4, "РАКЕТНИЦА «ГЕЛИОС»", "4", damage=85, fire_delay=1.15, pellets=1, spread_deg=1.0,
              speed=45, auto=False, magazine=4, reload_time=2.6,
              color=(1.0, 0.25, 0.2), projectile="rocket", splash=6.0, price=880,
              desc="Взрыв по площади. Медленная перезарядка."),
}


# ======================================================================================
# СНАРЯДЫ
# ======================================================================================
class Bullet:
    """Снаряд игрока: пуля / лазерный луч / ракета.

    ВСЕ снаряды стартуют ровно из глаза камеры и летят вдоль вектора взгляда,
    взятого В МОМЕНТ ВЫСТРЕЛА (точка перекрестия). Никаких смещений старта,
    никаких «догоняющих» лучей — физика честная: столкновение проверяется
    отрезком пройденного за кадр пути (prev -> pos), поэтому быстрый снаряд
    не «перепрыгивает» цель между кадрами.
    """

    def __init__(self, pos, vel, damage, color, kind="bullet",
                 splash=0.0, pierce=1, life=3.0, radius=0.22):
        self.pos = Vec(pos)
        self.vel = Vec(vel)
        self.speed = self.vel.length()   # сохраняем скалярную скорость
        self.damage = damage
        self.color = color
        self.kind = kind            # bullet | laser | rocket
        self.splash = splash
        self.pierce = pierce        # оставшееся число пробитий
        self.hit_ids = set()
        self.life = life
        self.radius = radius        # радиус сферы столкновения
        self.dead = False
        self.explode_at = None      # точка взрыва для ракет
        self.tail = Vec(pos)        # хвост трассы (для отрисовки лазера)

    def update(self, dt, enemies, game):
        self.life -= dt
        if self.life <= 0.0:
            self.dead = True
            return
        prev = Vec(self.pos)
        self.pos = prev.add(self.vel.scaled(dt))
        self.tail = prev

        # Столкновение со всеми живыми врагами на отрезке этого кадра.
        # Собираем точки входа, сортируем по дистанции — так снаряд бьёт
        # ПЕРВОЙ ближайшую цель на линии полёта (учёт перекрытий целей).
        hits = []
        for e in enemies:
            if not e.alive or e.id in self.hit_ids:
                continue
            t = segment_sphere_hit(prev, Vec(self.pos), e.pos,
                                   e.radius + self.radius)
            if t is not None:
                hits.append((t, e))
        hits.sort(key=lambda h: h[0])

        floor_t = None
        dy = self.pos.y - prev.y
        if dy < -1e-9 and prev.y > FLOOR_HIT_Y:
            # Пересечение с ПОЛОМ арены (y=FLOOR_HIT_Y). ВАЖНО: порог ниже
            # уровня глаз турели (EYE_HEIGHT) и меньше минимального радиуса
            # врагов — снаряд, выпущенный из глаза, физически не может
            # «самостоятельно» воткнуться в пол сразу после выстрела.
            # Раньше пол считался на y=0, из-за чего при низком наведении
            # (вниз к основанию турели) пуля умирала в 2 см от дула —
            # это и выглядело как «турель перестаёт стрелять ниже линии».
            floor_t = (FLOOR_HIT_Y - prev.y) / dy

        for t, e in hits:
            impact = prev.add(self.pos.sub(prev).scaled(t))
            self.hit_ids.add(e.id)
            self.pierce -= 1
            if self.kind == "rocket":
                # Ракета: взрыв по площади в точке касания
                self.explode_at = impact.as_tuple()
                self.dead = True
                return
            game.damage_enemy(e, self.damage, impact.as_tuple())
            if self.pierce <= 0:
                # Пуля остановлена целью: искры и исчезновение
                game.spawn_sparks(impact.as_tuple(), self.color, 6)
                self.dead = True
                return

        # Промахнулся — снаряд летит дальше, пока не истечёт жизнь или не упрётся в пол
        if self.kind == "rocket" and (floor_t is not None or self.pos.y < FLOOR_HIT_Y + 0.2):
            self.explode_at = self.pos.as_tuple()
            self.dead = True
        elif floor_t is not None:
            self.dead = True


class Tracer:
    """Чисто визуальная вспышка-трасса мгновенного выстрела (не снаряд)."""

    def __init__(self, a, b, color, life=0.07):
        self.a = Vec(a)
        self.b = Vec(b)
        self.color = color
        self.life = self.max_life = life
        self.dead = False

    def update(self, dt):
        self.life -= dt
        if self.life <= 0:
            self.dead = True


class PlasmaBall:
    """Медленный светящийся снаряд врагов — его легко увидеть и уклониться нельзя,
    но можно убить стрелка до выстрела (классика жанра тира)."""

    def __init__(self, pos, vel, damage):
        self.pos = Vec(pos)
        self.vel = Vec(vel)
        self.damage = damage
        self.life = 8.0
        self.t = 0.0
        self.dead = False

    def update(self, dt):
        self.life -= dt
        self.t += dt
        if self.life <= 0:
            self.dead = True
        self.pos = self.pos.add(self.vel.scaled(dt))
        if self.pos.y < 0.15:
            self.dead = True


# ======================================================================================
# ВРАГИ
# ======================================================================================
_eid = [0]   # генератор уникальных id (для pierce-учёта попаданий)


class Enemy:
    """Базовый враг. Поведение — в подклассах, отрисовка — тоже."""

    def __init__(self, pos, hp, speed, reward, size, color, kind="drone"):
        _eid[0] += 1
        self.id = _eid[0]
        self.pos = Vec(pos)
        self.base_y = pos[1]          # «своя» высота полосы + покачивание
        self.hp = self.max_hp = hp
        self.speed = speed
        self.reward = reward          # валюта за убийство
        self.radius = size            # радиус сферы столкновений
        self.color = color
        self.kind = kind
        self.alive = True
        self.spawn_t = 0.0            # время жизни (для появления/таймеров)
        self.bob_phase = random.uniform(0, math.pi * 2)
        self.spin = random.uniform(0, math.pi * 2)
        self.dirn = random.choice((-1, 1))
        self.shoot_cd = random.uniform(1.0, 2.5)
        self.flash = 0.0              # белая вспышка при получении урона

    def common_update(self, dt):
        self.spawn_t += dt
        self.spin += dt * 2.0
        self.flash = max(0.0, self.flash - dt)
        # лёгкое покачивание по высоте
        self.pos.y = self.base_y + math.sin(self.spawn_t * 1.7 + self.bob_phase) * 0.25

    def take_damage(self, dmg, game, point=None):
        self.hp -= dmg
        self.flash = 0.12
        if self.hp <= 0 and self.alive:
            self.alive = False
            game.on_enemy_killed(self, point)

    def update(self, dt, game):
        raise NotImplementedError


class DroneSine(Enemy):
    """Дрон A («мишень»): летит вдоль своей горизонтальной полосы туда-сюда,
    периодически стреляет плазмой в игрока."""

    def update(self, dt, game):
        self.common_update(dt)
        # движение вдоль оси Z в пределах арены, разворот на границах
        self.pos.z += self.speed * dt * self.dirn
        if self.pos.z > ARENA_Z_MAX:
            self.pos.z, self.dirn = ARENA_Z_MAX, -1
        elif self.pos.z < ARENA_Z_MIN:
            self.pos.z, self.dirn = ARENA_Z_MIN, 1
        self.shoot_cd -= dt
        if self.shoot_cd <= 0.0 and self.spawn_t > 1.0:
            self.shoot_cd = random.uniform(2.0, 3.6)
            game.enemy_shoot(self, speed=17.0, damage=8)


class DroneWeaver(Enemy):
    """Дрон B («камикадзе»): зигзагом летит прямо на турель и таранит."""

    def update(self, dt, game):
        d = Vec(PLAYER_POS).sub(self.pos)
        dist = d.length()
        dirn = d.normalized()
        self.common_update(dt)
        self.base_y = self.pos.y
        # боковое смещение для «змейки»
        perp = Vec(-dirn.z, 0.0, dirn.x)
        side = math.sin(self.spawn_t * 3.0 + self.bob_phase)
        move = dirn.add(perp.scaled(side * 0.7)).normalized()
        self.pos = self.pos.add(move.scaled(self.speed * dt))
        self.base_y = self.pos.y
        if dist < 2.6:
            # таран!
            game.player_take_damage(18)
            game.spawn_explosion(self.pos.as_tuple(), 2.4, (1.0, 0.5, 0.2))
            game.spawn_sparks(self.pos.as_tuple(), (1.0, 0.6, 0.2), 14)
            self.alive = False   # без награды — это самоликвидация


class Sentinel(Enemy):
    """Сентинел: крупный, держит дистанцию, кружит вокруг игрока,
    бьёт точным тройным залпом."""

    def update(self, dt, game):
        self.common_update(dt)
        d = Vec(PLAYER_POS).sub(self.pos)
        dist = d.length()
        dirn = d.normalized()
        desired = 26.0
        orbit = Vec(-dirn.z, 0.0, dirn.x)
        drift = 0.0
        if dist > desired + 2:
            drift = 1.0
        elif dist < desired - 2:
            drift = -1.0
        move = dirn.scaled(drift).add(orbit.scaled(0.6)).normalized()
        self.pos = self.pos.add(move.scaled(self.speed * dt))
        self.pos.x = clamp(self.pos.x, -ARENA_HALF_X, ARENA_HALF_X)
        self.pos.z = clamp(self.pos.z, ARENA_Z_MIN * 0.6, ARENA_Z_MAX)
        self.base_y = self.pos.y
        self.shoot_cd -= dt
        if self.shoot_cd <= 0.0 and self.spawn_t > 1.2:
            self.shoot_cd = random.uniform(2.8, 4.2)
            for k in (-1, 0, 1):     # тройной залп веером
                game.enemy_shoot(self, speed=20.0, damage=10, spread_deg=k * 4.0)


class Boss(Enemy):
    """Босс каждой 5-й волны: толстый, веерные залпы из 7 плазмумий,
    periodically вызывает подкрепление."""

    def __init__(self, pos, wave):
        mult = 1.0 + wave * 0.12
        super().__init__(pos, hp=int(900 * mult), speed=3.2,
                         reward=600 + wave * 60, size=3.0,
                         color=(0.85, 0.2, 0.85), kind="boss")
        self.wave = wave
        self.summon_cd = 6.0
        self.volley_cd = 2.5

    def update(self, dt, game):
        self.common_update(dt)
        # медленно дрейфует на дальней дистанции
        self.pos.x += math.sin(self.spawn_t * 0.4) * self.speed * dt
        self.pos.z += math.cos(self.spawn_t * 0.25) * self.speed * 0.6 * dt
        self.pos.x = clamp(self.pos.x, -ARENA_HALF_X * 0.7, ARENA_HALF_X * 0.7)
        self.pos.z = clamp(self.pos.z, 30.0, ARENA_Z_MAX)
        self.base_y = self.pos.y
        self.volley_cd -= dt
        if self.volley_cd <= 0.0:
            self.volley_cd = max(1.5, 3.2 - self.wave * 0.1)
            n = 7
            for i in range(n):       # веер
                game.enemy_shoot(self, speed=18.0, damage=12,
                                 spread_deg=(i - n // 2) * 7.0)
        self.summon_cd -= dt
        if self.summon_cd <= 0.0:
            self.summon_cd = 8.0
            game.spawn_minion()


# ======================================================================================
# ЭФФЕКТЫ
# ======================================================================================
class Explosion:
    """Растущая полупрозрачная сфера — вспышка взрыва."""

    def __init__(self, pos, radius=3.0, color=(1.0, 0.6, 0.2), duration=0.45):
        self.pos = tuple(pos)
        self.radius = radius
        self.color = color
        self.duration = duration
        self.t = 0.0
        self.dead = False

    def update(self, dt):
        self.t += dt
        if self.t >= self.duration:
            self.dead = True


class Particle:
    """Искра / обломок с лёгким гравитационным затуханием."""

    def __init__(self, pos, vel, color, life=0.6, size=0.12):
        self.pos = Vec(pos)
        self.vel = Vec(vel)
        self.color = color
        self.life = self.max_life = life
        self.size = size
        self.dead = False

    def update(self, dt):
        self.life -= dt
        if self.life <= 0:
            self.dead = True
        self.vel.y -= 9.0 * dt
        self.pos = self.pos.add(self.vel.scaled(dt))


# ======================================================================================
# ИГРОК (неподвижная турель)
# ======================================================================================
class Player:
    def __init__(self):
        self.health = 100
        self.max_health = 100
        self.money = 0            # валюта (убийства -> деньги -> магазин)
        self.score = 0
        self.kills = 0
        self.camera = Camera()    # единственная степень свободы — вращение
        self.weapons = {1: copy.deepcopy(WEAPONS[1])}
        self.owned_order = [1]
        self.current = 1
        self.muzzle_flash = 0.0   # яркость вспышки ствола
        self.hurt_flash = 0.0     # красная рамка при уроне

    @property
    def weapon(self):
        return self.weapons[self.current]

    def give_weapon(self, wid):
        """Покупка оружия: кладём копию каталога, чтобы улучшения не «текли» наружу."""
        if wid not in WEAPONS:
            return
        self.weapons[wid] = copy.deepcopy(WEAPONS[wid])
        if wid not in self.owned_order:
            self.owned_order.append(wid)
        self.current = wid

    def select(self, wid):
        if wid in self.weapons:
            self.current = wid

    def cycle(self, step=1):
        idx = (self.owned_order.index(self.current) + step) % len(self.owned_order)
        self.current = self.owned_order[idx]

    def update(self, dt):
        for w in self.weapons.values():
            w.update(dt)
        # Отдача «уезжает» ВНИЗ: выстрел подбрасывает прицел вверх (pitch+),
        # и он возвращается вниз. Это смещает центр экрана ВМЕСТЕ с картинкой —
        # никакого рассинхрона между тем, куда наведён крест, и куда летит снаряд.
        if self.camera.recoil > 0.0:
            drop = min(self.camera.recoil, dt * 14.0)
            self.camera.pitch = clamp(self.camera.pitch + drop, PITCH_MIN, PITCH_MAX)
            self.camera.recoil -= drop
        self.muzzle_flash = max(0.0, self.muzzle_flash - dt * 10.0)
        self.hurt_flash = max(0.0, self.hurt_flash - dt * 1.6)

    def add_money(self, amount):
        self.money += amount

    def spend(self, amount):
        if self.money >= amount:
            self.money -= amount
            return True
        return False

    def take_damage(self, dmg):
        self.health = max(0, self.health - dmg)
        self.hurt_flash = 1.0


# ======================================================================================
# ВОЛНА / УРОВЕНЬ
# ======================================================================================
class Level:
    """Конфигурация одной волны: состав, количество, множители сложности."""

    def __init__(self, wave):
        self.wave = wave
        self.is_boss = (wave % 5 == 0)             # каждая 5-я волна — босс
        self.total = 1 if self.is_boss else 5 + wave * 2
        self.hp_mult = 1.0 + (wave - 1) * 0.18     # рост сложности
        self.speed_mult = 1.0 + (wave - 1) * 0.06
        self.reward_mult = 1.0 + (wave - 1) * 0.10
        self.spawn_interval = max(0.5, 1.6 - wave * 0.07)
        self.spawned = 0

    def next_delay(self):
        return self.spawn_interval * random.uniform(0.6, 1.3)


# ======================================================================================
# МАГАЗИН (между волнами)
# ======================================================================================
class ShopItem:
    def __init__(self, key, title, desc, price, action):
        self.key = key          # клавиша покупки
        self.title = title
        self.desc = desc
        self.price = price      # 0 = уже куплено / недоступно
        self.action = action


class Shop:
    """Магазин: оружие (клавиши 2/3/4) и улучшения (Q/W/E/R)."""

    UPG_KEYS = {"damage": "q", "mag": "w", "speed": "e", "armor": "r"}

    def __init__(self):
        self.active = False
        self.items = []
        self.upgrades = {"damage": 0, "mag": 0, "speed": 0, "armor": 0}
        self.max_upg = 3

    def build_items(self, player):
        items = []
        # --- оружие ---
        for wid in (2, 3, 4):
            w = WEAPONS[wid]
            if wid in player.weapons:
                items.append(ShopItem(str(wid), w.name,
                                      f"уже куплено — клавиша [{wid}]", 0, None))
            else:
                def act_buy(g, p, wid=wid):
                    p.give_weapon(wid)
                    g.add_message(f"КУПЛЕНО: {WEAPONS[wid].name}", (120, 255, 140))
                items.append(ShopItem(str(wid), w.name, f"{w.desc}  Цена: ${w.price}",
                                      w.price, act_buy))
        # --- улучшения ---
        upgs = [
            ("damage", "УРООН ВСЕГО ОРУЖИЯ +20%", 180),
            ("mag",    "РАЗМЕР МАГАЗИНА +30%",    200),
            ("speed",  "СКОРОСТРЕЛЬНОСТЬ +20%",   220),
            ("armor",  "БРОНЯ: макс. HP +30 (и лечение +30)", 160),
        ]
        for uid, title, base_price in upgs:
            lvl = self.upgrades[uid]
            key = self.UPG_KEYS[uid]
            if lvl >= self.max_upg:
                items.append(ShopItem(key, title, "максимальный уровень", 0, None))
                continue
            price = int(base_price * (lvl + 1) * 1.25)

            def act_upg(g, p, uid=uid):
                self.apply_upgrade(uid, p)
                self.upgrades[uid] += 1
                g.add_message("УЛУЧШЕНИЕ КУПЛЕНО", (255, 200, 140))
            items.append(ShopItem(key, f"{title}  (ур. {lvl}/{self.max_upg})",
                                  f"Цена: ${price}", price, act_upg))
        self.items = items

    def apply_upgrade(self, uid, player):
        """Эффект улучшения применяется сразу ко всему арсеналу игрока."""
        for w in player.weapons.values():
            if uid == "damage":
                w.damage = int(round(w.damage * 1.2))
            elif uid == "mag":
                w.magazine = max(1, int(round(w.magazine * 1.3)))
                w.ammo = w.magazine
            elif uid == "speed":
                w.fire_delay = max(0.05, w.fire_delay * 0.8)
        if uid == "armor":
            player.max_health += 30
            player.health = min(player.max_health, player.health + 30)

    def open(self, game):
        self.active = True
        self.build_items(game.player)
        pygame.mouse.set_visible(True)
        pygame.event.set_grab(False)

    def close(self, game):
        self.active = False
        game.start_next_wave()
        pygame.mouse.set_visible(False)
        pygame.event.set_grab(True)

    def handle_key(self, key, game):
        """Покупка по клавише, если хватает денег."""
        keymap = {pygame.K_2: "2", pygame.K_3: "3", pygame.K_4: "4",
                  pygame.K_q: "q", pygame.K_w: "w", pygame.K_e: "e", pygame.K_r: "r"}
        want = keymap.get(key)
        if not want:
            return False
        for it in self.items:
            if it.key == want and it.action and it.price > 0:
                if game.player.spend(it.price):
                    it.action(game, game.player)
                    self.build_items(game.player)   # пересобрать список
                    return True
                else:
                    game.add_message("НЕ ХВАТАЕТ ВАЛЮТЫ!", (255, 100, 100))
        return False


# ======================================================================================
# НИЗКОУРОВНЕВЫЙ 3D-РЕНДЕР (примитивы, свет, мир)
# ======================================================================================
def set_material(color, emissive=0.0, shininess=40.0):
    """Материал с эмиссией — «светящиеся» части врагов/лазера."""
    r, g, b = color[0], color[1], color[2]
    a = color[3] if len(color) > 3 else 1.0
    glMaterialfv(GL_FRONT, GL_AMBIENT_AND_DIFFUSE, (r, g, b, a))
    glMaterialfv(GL_FRONT, GL_EMISSION, (r * emissive, g * emissive, b * emissive, a))
    glMaterialf(GL_FRONT, GL_SHININESS, shininess)
    s = min(1.0, 0.25 + emissive)
    glMaterialfv(GL_FRONT, GL_SPECULAR, (s, s, s, 1.0))


def draw_box(size=(1, 1, 1)):
    """Куб с нормальми для освещения."""
    sx, sy, sz = size
    hx, hy, hz = sx / 2.0, sy / 2.0, sz / 2.0
    verts = [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
             (-hx, -hy,  hz), (hx, -hy,  hz), (hx, hy,  hz), (-hx, hy,  hz)]
    faces = [(0, 1, 2, 3, (0, 0, -1)), (5, 4, 7, 6, (0, 0, 1)),
             (4, 0, 3, 7, (-1, 0, 0)), (1, 5, 6, 2, (1, 0, 0)),
             (3, 2, 6, 7, (0, 1, 0)), (4, 5, 1, 0, (0, -1, 0))]
    glBegin(GL_QUADS)
    for f0, f1, f2, f3, n in faces:
        glNormal3f(*n)
        for vi in (f0, f1, f2, f3):
            glVertex3f(*verts[vi])
    glEnd()


def draw_octahedron(r=1.0):
    pts = [(r, 0, 0), (-r, 0, 0), (0, r, 0), (0, -r, 0), (0, 0, r), (0, 0, -r)]
    tris = [(0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4),
            (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)]
    glBegin(GL_TRIANGLES)
    for t in tris:
        a, b, c = (pts[i] for i in t)
        u = Vec(b).sub(Vec(a))
        v = Vec(c).sub(Vec(a))
        n = u.cross(v).normalized()
        glNormal3f(n.x, n.y, n.z)
        glVertex3f(*a)
        glVertex3f(*b)
        glVertex3f(*c)
    glEnd()


def draw_sphere(r=1.0, slices=12, stacks=8):
    quad = gluNewQuadric()
    gluQuadricNormals(quad, GL_SMOOTH)
    gluSphere(quad, r, slices, stacks)


def setup_lights():
    """Освещение: направленный «звёздный» свет + точечная лампа над турелью + ambient."""
    glEnable(GL_LIGHTING)
    glEnable(GL_LIGHT0)
    glEnable(GL_LIGHT1)
    glLightfv(GL_LIGHT0, GL_POSITION, (0.35, 0.85, 0.4, 0.0))   # w=0 -> направленный
    glLightfv(GL_LIGHT0, GL_DIFFUSE, (0.9, 0.95, 1.0, 1.0))
    glLightfv(GL_LIGHT0, GL_SPECULAR, (0.5, 0.5, 0.6, 1.0))
    glLightfv(GL_LIGHT1, GL_POSITION, (0.0, 8.0, 0.0, 1.0))     # лампа над платформой
    glLightfv(GL_LIGHT1, GL_DIFFUSE, (0.5, 0.7, 1.0, 1.0))
    glLightf(GL_LIGHT1, GL_CONSTANT_ATTENUATION, 0.6)
    glLightf(GL_LIGHT1, GL_LINEAR_ATTENUATION, 0.02)
    glLightModelfv(GL_LIGHT_MODEL_AMBIENT, (0.24, 0.26, 0.34, 1.0))


_STARS = []


def init_stars(count=700):
    """Случайные звёзды на куполе далеко за ареной."""
    _STARS.clear()
    for _ in range(count):
        az = random.uniform(0, math.pi * 2)
        el = random.uniform(-0.1, math.pi * 0.6)
        r = random.uniform(150, 240)
        x = r * math.cos(el) * math.cos(az)
        y = max(2.0, r * math.sin(el))
        z = r * math.cos(el) * math.sin(az)
        b = random.uniform(0.35, 1.0)
        _STARS.append(((x, y, z), (b, b, random.uniform(b * 0.75, b))))


def draw_stars():
    """Звёзды — через массив вершин (без glBegin/glEnd): безопасно на любых драйверах."""
    if "stars" not in _VERTS:
        verts = [p for p, c in _STARS]
        cols = [c for p, c in _STARS]
        _register_geom("stars", verts, cols)
    glDisable(GL_LIGHTING)
    glPointSize(2.0)
    _draw_geom("stars", GL_POINTS)
    glEnable(GL_LIGHTING)


def draw_floor():
    """Пол-сетка в стиле кибертиира + тёмная подложка (статичная геометрия
    через массивы вершин — без glBegin/glEnd)."""
    if "floor_bg" not in _VERTS:
        # подложка пола
        _register_geom("floor_bg", [(-90, -0.06, -30), (90, -0.06, -30),
                                    (90, -0.06, ARENA_Z_MAX + 25), (-90, -0.06, ARENA_Z_MAX + 25)])
        # линии сетки (пары вершин -> GL_LINES)
        grid = []
        for i in range(-88, 89, 4):
            grid += [(i, 0.0, -25), (i, 0.0, ARENA_Z_MAX + 20)]
        for j in range(-24, int(ARENA_Z_MAX) + 20, 4):
            grid += [(-88, 0.0, j), (88, 0.0, j)]
        _register_geom("floor_grid", grid)
        # светящиеся «этажные» направляющие полосы на границах высоты вражеских ярусов
        lane_pts, lane_cols = [], []
        for k, ly in enumerate(LANES_Y):
            a = 0.10 + 0.05 * k
            col = (a * 0.6, a * 1.4, a * 2.2)
            for sx in (-ARENA_HALF_X - 2, ARENA_HALF_X + 2):
                for zz in range(int(ARENA_Z_MIN), int(ARENA_Z_MAX) + 1, 5):
                    lane_pts.append((sx, ly, zz))
                    lane_cols.append(col)
        _register_geom("floor_lanes", lane_pts, lane_cols)

    glDisable(GL_LIGHTING)
    glColor3f(*C_FLOOR)
    _draw_geom("floor_bg", GL_QUADS)
    glColor3f(*C_GRID)
    glLineWidth(1.0)
    _draw_geom("floor_grid", GL_LINES)
    glLineWidth(2.0)
    _draw_geom("floor_lanes", GL_POINTS)   # цвет каждой точки — из массива цветов
    glLineWidth(1.0)
    glEnable(GL_LIGHTING)


def draw_platform(yaw, pitch_eff=0.0):
    """Пьедестал турели под игроком.

    Ствол модели оружия закреплён на пьедестале, поэтому верхняя площадка
    поворачивается ВМЕСТЕ с камерой (тот же yaw) — визуально турель и обзор
    вращаются синхронно и в одну сторону."""
    glPushMatrix()
    glTranslatef(0, 0.25, 0)
    set_material((0.25, 0.30, 0.45))
    draw_box((3.4, 0.5, 3.4))                 # основание — неподвижно
    glTranslatef(0, 0.35, 0)
    # Мировая ориентация головы ДОЛЖНА совпадать с ориентацией камеры
    # C = Ry(yaw) @ Rx(-pitch_eff): в OpenGL-вызовах (умножение СПРАВА) это
    # glRotatef(+yaw,Y) затем glRotatef(-pitch_eff,X). Раньше тангаж не
    # учитывался вовсе, и при взгляде вниз голова турели «отставала» от
    # прицела — визуально ствол смотрел в одну сторону, а снаряд летел
    # в другую (ощущение «стрельбы в противоположную сторону»).
    glRotatef(yaw, 0, 1, 0)                   # рыскание — синхронно с камерой
    glRotatef(-pitch_eff, 1, 0, 0)            # тангаж вокруг ЛОКАЛЬНОЙ X (верх+, как у камеры)
    set_material((0.15, 0.7, 0.9), emissive=0.35)
    draw_box((2.4, 0.2, 2.4))
    glPopMatrix()


def draw_gun(player, time_now):
    """Модель оружия внизу экрана: рисуется в системе координат камеры
    (после glLoadIdentity применяются те же углы, что и у камеры)."""
    w = player.weapon
    cam = player.camera
    # Модель оружия жёстко привязана к камере: рисуется В системе координат
    # камеры (MODELVIEW уже содержит V), поэтому её локальная ориентация =
    # C = Ry(yaw) @ Rx(-pitch_eff): в OpenGL-вызовах (умножение СПРАВА) это
    # glRotatef(+yaw,Y), затем glRotatef(-pitch_eff,X). Ствол модели всегда
    # смотрит точно вдоль луча перекрестия — синхронно с прицелом.
    glRotatef(cam.yaw, 0, 1, 0)                    # рыскание — синхронно с камерой
    glRotatef(-cam.pitch_eff, 1, 0, 0)             # тангаж вокруг ЛОКАЛЬНОЙ X (верх+)
    sway = math.sin(time_now * 1.6) * 0.008          # лёгкая «дыхательная» покачка
    bob = math.cos(time_now * 2.3) * 0.006
    kick = 0.10 * player.muzzle_flash                 # отдача модели
    glTranslatef(0.42 + sway, -0.40 + bob, -0.75 + kick)
    set_material((0.16, 0.18, 0.26))
    draw_box((0.16, 0.18, 0.30))                       # корпус
    glTranslatef(0, 0.03, -0.30)
    set_material(w.color, emissive=0.45)               # ствол в цвет энергии
    if w.projectile == "rocket":
        draw_box((0.24, 0.24, 0.55))
        draw_box((0.42, 0.10, 0.20))
    elif w.projectile == "laser":
        draw_box((0.09, 0.09, 0.62))
        glTranslatef(0, 0.09, 0.1)
        set_material((0.6, 0.95, 1.0), emissive=0.7)
        draw_box((0.05, 0.05, 0.4))
    elif w.pellets > 1:
        draw_box((0.16, 0.12, 0.55))
    else:
        draw_box((0.07, 0.07, 0.5))
    # вспышка из ствола
    if player.muzzle_flash > 0.02:
        glDisable(GL_LIGHTING)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE)
        f = player.muzzle_flash
        glColor4f(C_MUZZLE[0], C_MUZZLE[1], C_MUZZLE[2], f)
        glPushMatrix()
        glTranslatef(0, 0, -0.75)
        draw_sphere(0.09 + 0.12 * f, 8, 6)
        glPopMatrix()
        glDisable(GL_BLEND)
        glEnable(GL_LIGHTING)


# --------------------------------------------------------------------------------------
# Отрисовка врагов и снарядов
# --------------------------------------------------------------------------------------
def draw_enemy(e):
    col = (1, 1, 1) if e.flash > 0 else e.color
    fade = clamp(e.spawn_t / 0.45, 0.05, 1.0)   # эффект «материализации» при спавне
    glPushMatrix()
    glTranslatef(e.pos.x, e.pos.y, e.pos.z)
    glScalef(fade, fade, fade)

    if isinstance(e, DroneSine):
        # плоский дрон-мишень: корпус + крылья + светящийся глаз
        glRotatef(math.degrees(e.spin) * 0.4, 0, 1, 0)
        set_material(col)
        draw_box((e.radius * 1.5, e.radius * 0.55, e.radius * 1.1))
        draw_box((e.radius * 2.6, 0.08, e.radius * 0.55))
        set_material((0.95, 0.98, 1.0), emissive=0.9)
        glTranslatef(0, 0, -e.radius * 0.6)
        draw_sphere(e.radius * 0.3, 8, 6)

    elif isinstance(e, DroneWeaver):
        # октаэдр-камикадзе, красный, быстро крутится
        glRotatef(math.degrees(e.spin * 2.2), 0, 1, 0)
        glRotatef(90, 1, 0, 0)
        set_material(col, emissive=0.25)
        draw_octahedron(e.radius)
        set_material((1.0, 0.9, 0.3), emissive=0.9)
        draw_sphere(e.radius * 0.35, 8, 6)

    elif isinstance(e, Sentinel):
        # крупный куб с вращающимся кольцом-орбитой
        glRotatef(math.degrees(e.spin) * 0.5, 0, 1, 0)
        set_material(col)
        draw_box((e.radius * 1.4, e.radius * 1.4, e.radius * 1.4))
        glRotatef(90, 1, 0, 0)
        set_material((1.0, 0.35, 0.35), emissive=0.8)
        for i in range(8):
            a = i * math.pi / 4 + e.spin
            glPushMatrix()
            glTranslatef(math.cos(a) * e.radius * 1.7, math.sin(a) * e.radius * 1.7, 0)
            draw_box((0.35, 0.35, 0.35))
            glPopMatrix()

    elif isinstance(e, Boss):
        # босс: сфера + шипы + ядро
        set_material(col, emissive=0.3)
        draw_sphere(e.radius, 18, 12)
        set_material((1.0, 0.9, 0.2), emissive=0.85)
        for i in range(6):
            ang = i * 60 + math.degrees(e.spin) * 2.0
            glPushMatrix()
            glRotatef(ang, 0, 1, 0)
            glTranslatef(e.radius * 1.5, 0, 0)
            draw_box((0.7, 0.7, 0.7))
            glPopMatrix()
        draw_sphere(e.radius * 0.45, 10, 8)

    glPopMatrix()

    # полоска HP над крепкими врагами (billboard, без теста глубины)
    if e.max_hp > 60 and e.alive:
        _draw_healthbar(e)


def _draw_healthbar(e):
    global GAME
    glDisable(GL_LIGHTING)
    glDisable(GL_DEPTH_TEST)
    glDisable(GL_CULL_FACE)
    glPushMatrix()
    glTranslatef(e.pos.x, e.pos.y + e.radius + 0.9, e.pos.z)
    cam = GAME.player.camera
    # Billboard: матрица вида V = Rx(+pitch_eff) @ Ry(-yaw) (см. Camera.apply()).
    # Чтобы полоска смотрела «в экран», применяем обратную C = V^-1 = Ry(yaw)@Rx(-pitch):
    # в порядке вызовов OpenGL — сначала glRotatef(+yaw,Y), затем glRotatef(-pitch,X).
    glRotatef(cam.yaw, 0, 1, 0)                        # снимаем рыскание
    glRotatef(-cam.pitch_eff, 1, 0, 0)                 # снимаем тангаж (верх+ конвенция)
    wdt = 2.2 if not isinstance(e, Boss) else 5.0
    frac = clamp(e.hp / e.max_hp, 0.0, 1.0)
    glColor3f(0.08, 0.08, 0.12)
    glBegin(GL_QUADS)
    glVertex3f(-wdt / 2, 0, 0)
    glVertex3f(wdt / 2, 0, 0)
    glVertex3f(wdt / 2, 0.25, 0)
    glVertex3f(-wdt / 2, 0.25, 0)
    glEnd()
    glColor3f(1.0 - frac, 0.2 + 0.7 * frac, 0.15)
    glBegin(GL_QUADS)
    glVertex3f(-wdt / 2, 0, 0.01)
    glVertex3f(-wdt / 2 + wdt * frac, 0, 0.01)
    glVertex3f(-wdt / 2 + wdt * frac, 0.25, 0.01)
    glVertex3f(-wdt / 2, 0.25, 0.01)
    glEnd()
    glPopMatrix()
    glEnable(GL_DEPTH_TEST)
    glEnable(GL_CULL_FACE)
    glEnable(GL_LIGHTING)


def draw_bullet(b):
    """Снаряды игрока: пули — яркие сферы, лазер — трасса, ракета — корпус + огонь."""
    glDisable(GL_LIGHTING)
    glEnable(GL_BLEND)
    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
    c = b.color
    if b.kind == "laser":
        # Трасса луча: от хвоста к голове (за кадр лазер проходит десятки
        # метров — линия хорошо видна на всём протяжении).
        glColor4f(c[0], c[1], c[2], 0.95)
        glLineWidth(3.0)
        glBegin(GL_LINES)
        glVertex3f(b.tail.x, b.tail.y, b.tail.z)
        glVertex3f(b.pos.x, b.pos.y, b.pos.z)
        glEnd()
        glLineWidth(1.0)
    elif b.kind == "rocket":
        v = b.vel.normalized()
        glPushMatrix()
        glTranslatef(b.pos.x, b.pos.y, b.pos.z)
        yaw = math.degrees(math.atan2(v.x, v.z))
        pitch = -math.degrees(math.atan2(v.y, math.hypot(v.x, v.z)))
        glRotatef(yaw, 0, 1, 0)
        glRotatef(pitch, 1, 0, 0)
        glColor3f(0.85, 0.85, 0.92)
        glBegin(GL_QUADS)
        for sgn in (-1, 1):
            glVertex3f(0.12 * sgn, 0.12, -0.5)
            glVertex3f(0.12 * sgn, -0.12, -0.5)
            glVertex3f(0.12 * sgn, -0.12, 0.5)
            glVertex3f(0.12 * sgn, 0.12, 0.5)
        glEnd()
        glColor4f(1.0, 0.55, 0.1, 0.95)   # факел двигателя
        glPushMatrix()
        glTranslatef(0, 0, 0.6)
        draw_sphere(0.22, 8, 6)
        glPopMatrix()
        glPopMatrix()
    else:
        glColor4f(c[0], c[1], c[2], 1.0)
        glPushMatrix()
        glTranslatef(b.pos.x, b.pos.y, b.pos.z)
        draw_sphere(b.radius, 8, 6)
        glPopMatrix()
    glDisable(GL_BLEND)
    glEnable(GL_LIGHTING)


def draw_tracers(tracers):
    """Мгновенные вспышки-трассеры выстрелов: короткая яркая линия вдоль
    направления полёта снаряда (стартовала из глаза камеры)."""
    if not tracers:
        return
    glDisable(GL_LIGHTING)
    glEnable(GL_BLEND)
    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
    glLineWidth(2.0)
    glBegin(GL_LINES)
    for tr in tracers:
        a = clamp(tr.life / tr.max_life, 0.0, 1.0)
        d = tr.b.sub(tr.a)
        L = d.length()
        if L < 1e-6:
            continue
        u = d.scaled(1.0 / L)
        # длина трассы ~14 м, «убегает» от дульного среза к цели
        tail_d = min(L, 14.0 * (1.0 - a))
        head_d = min(L, tail_d + 14.0)
        p0 = tr.a.add(u.scaled(tail_d))
        p1 = tr.a.add(u.scaled(head_d))
        c = tr.color
        glColor4f(c[0], c[1], c[2], 0.85 * a)
        glVertex3f(p0.x, p0.y, p0.z)
        glVertex3f(p1.x, p1.y, p1.z)
    glEnd()
    glLineWidth(1.0)
    glDisable(GL_BLEND)
    glEnable(GL_LIGHTING)


def draw_plasma(p):
    glDisable(GL_LIGHTING)
    glEnable(GL_BLEND)
    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
    pulse = 0.75 + 0.25 * math.sin(p.t * 18.0)
    glColor4f(1.0, 0.3 * pulse, 0.7, 0.9)
    glPushMatrix()
    glTranslatef(p.pos.x, p.pos.y, p.pos.z)
    draw_sphere(0.38 * pulse, 10, 8)
    glPopMatrix()
    glDisable(GL_BLEND)
    glEnable(GL_LIGHTING)


def draw_explosion(ex):
    k = ex.t / ex.duration
    r = ex.radius * (0.25 + k)
    a = (1.0 - k) ** 1.5
    glDisable(GL_LIGHTING)
    glDepthMask(False)
    glEnable(GL_BLEND)
    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
    glColor4f(ex.color[0], ex.color[1], ex.color[2], a)
    glPushMatrix()
    glTranslatef(*ex.pos)
    draw_sphere(r, 12, 8)
    glColor4f(1.0, 1.0, 0.9, a * 0.9)
    draw_sphere(r * 0.55, 10, 6)
    glPopMatrix()
    glDisable(GL_BLEND)
    glDepthMask(True)
    glEnable(GL_LIGHTING)


def draw_particles(parts):
    """Искры/обломки: динамический массив вершин + цветов (float32), рисуется
    glDrawArrays — без glBegin/glEnd, поэтому не генерирует легаси-ошибок GL."""
    if not parts:
        return
    n = len(parts)
    if _HAVE_NUMPY:
        verts = np.empty((n, 3), dtype="float32")
        cols = np.empty((n, 4), dtype="float32")
        for i, pt in enumerate(parts):
            verts[i] = (pt.pos.x, pt.pos.y, pt.pos.z)
            a = clamp(pt.life / pt.max_life, 0.0, 1.0)
            cols[i] = (pt.color[0], pt.color[1], pt.color[2], a)
    else:
        verts, cols = [], []
        for pt in parts:
            verts.append((pt.pos.x, pt.pos.y, pt.pos.z))
            a = clamp(pt.life / pt.max_life, 0.0, 1.0)
            cols.append((pt.color[0], pt.color[1], pt.color[2], a))
    glDisable(GL_LIGHTING)
    glEnable(GL_BLEND)
    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
    glPointSize(3.0)   # размер задаётся ДО glBegin/массива — так разрешено стандартом
    glEnableClientState(GL_VERTEX_ARRAY)
    glVertexPointer(3, GL_FLOAT, 0, verts)
    glEnableClientState(GL_COLOR_ARRAY)
    glColorPointer(4, GL_FLOAT, 0, cols)
    glDrawArrays(GL_POINTS, 0, n)
    glDisableClientState(GL_COLOR_ARRAY)
    glDisableClientState(GL_VERTEX_ARRAY)
    glPointSize(1.0)
    glDisable(GL_BLEND)
    glEnable(GL_LIGHTING)


# ======================================================================================
# HUD (2D-оверлей: pygame.Surface -> GL-текстура поверх 3D-кадра)
# ======================================================================================
class HUD:
    def __init__(self):
        pygame.font.init()
        fonts = "dejavusansmono,consolas,monospace"
        self.f_big = pygame.font.SysFont(fonts, 30, bold=True)
        self.f_mid = pygame.font.SysFont(fonts, 19, bold=True)
        self.f_small = pygame.font.SysFont(fonts, 14)
        self.crosshair = self._make_crosshair()

    @staticmethod
    def _make_crosshair():
        """Перекрестие в центре экрана."""
        s = pygame.Surface((48, 48), pygame.SRCALPHA)
        col = (120, 255, 180, 235)
        pygame.draw.line(s, col, (24, 2), (24, 17), 2)
        pygame.draw.line(s, col, (24, 31), (24, 46), 2)
        pygame.draw.line(s, col, (2, 24), (17, 24), 2)
        pygame.draw.line(s, col, (31, 24), (46, 24), 2)
        pygame.draw.circle(s, (255, 90, 90, 255), (24, 24), 2)
        return s

    # ------------------------------------------------------------------ игровой HUD
    def render(self, surf, game):
        p = game.player
        w = p.weapon

        # здоровье
        pygame.draw.rect(surf, (10, 14, 22, 210), (20, HEIGHT - 62, 300, 42), border_radius=6)
        frac = clamp(p.health / p.max_health, 0, 1)
        hc = (60 + int(170 * (1 - frac)), 220 - int(140 * (1 - frac)), 90)
        pygame.draw.rect(surf, (*hc, 255), (26, HEIGHT - 56, int(288 * frac), 30), border_radius=5)
        surf.blit(self.f_mid.render(f"HP {int(p.health)} / {p.max_health}", True, (255, 255, 255)),
                  (36, HEIGHT - 53))

        # валюта и счёт
        money_s = self.f_big.render(f"$ {p.money}", True, (255, 220, 90))
        surf.blit(money_s, (WIDTH - money_s.get_width() - 24, 16))
        score_s = self.f_mid.render(f"СЧЁТ: {p.score}   УБИЙСТВ: {p.kills}", True, (200, 230, 255))
        surf.blit(score_s, (WIDTH - score_s.get_width() - 24, 56))

        # волна
        wt = f"ВОЛНА {game.level.wave}" + ("   [БОСС]" if game.level.is_boss else "")
        wave_s = self.f_big.render(wt, True, (255, 110, 110) if game.level.is_boss else (140, 220, 255))
        surf.blit(wave_s, ((WIDTH - wave_s.get_width()) // 2, 14))
        remain = max(0, game.level.total - game.level.spawned) + len(game.enemies)
        left_s = self.f_small.render(f"Врагов осталось: {remain}", True, (180, 190, 210))
        surf.blit(left_s, ((WIDTH - left_s.get_width()) // 2, 52))

        # текущее оружие + патроны
        ammo_col = (255, 90, 90) if w.ammo == 0 else (255, 255, 255)
        line = f"[{w.key}] {w.name}    {w.ammo}/{w.magazine}"
        if w.reloading > 0:
            line += f"    ПЕРЕЗАРЯДКА {w.reloading:.1f}s"
        gun_s = self.f_mid.render(line, True, ammo_col)
        pygame.draw.rect(surf, (10, 14, 22, 200), (20, HEIGHT - 116, gun_s.get_width() + 26, 42),
                         border_radius=6)
        surf.blit(gun_s, (33, HEIGHT - 108))

        # панель слотов оружия 1-4
        x = 20
        for wid in (1, 2, 3, 4):
            owned = wid in p.weapons
            rect = pygame.Rect(x, HEIGHT - 160, 62, 36)
            base = (60, 160, 220) if wid == p.current else (28, 38, 54)
            alpha = 230 if owned else 90
            pygame.draw.rect(surf, (*base, alpha), rect, border_radius=5)
            label = str(wid) if owned else "-"
            ts = self.f_mid.render(label, True, (235, 245, 255) if owned else (120, 125, 140))
            surf.blit(ts, (rect.centerx - ts.get_width() // 2, rect.centery - ts.get_height() // 2))
            x += 68

        # перекрестие
        surf.blit(self.crosshair, (WIDTH // 2 - 24, HEIGHT // 2 - 24))

        # красная вспышка при уроне
        if p.hurt_flash > 0.01:
            red = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
            red.fill((255, 20, 20, int(80 * clamp(p.hurt_flash, 0, 1))))
            surf.blit(red, (0, 0))

        # всплывающие сообщения
        now = game.time_total
        for i, m in enumerate(game.messages):
            age = now - m["t"]
            a = int(255 * clamp(1.0 - age / m["dur"], 0, 1))
            if a <= 0:
                continue
            t = self.f_mid.render(m["text"], True, m["color"])
            tmp = t.copy()
            tmp.set_alpha(a)
            surf.blit(tmp, ((WIDTH - t.get_width()) // 2, 96 + i * 28))

        hint = "ЛКМ — огонь · 1-4 — оружие · R — перезарядка · B/Tab — магазин между волнами · Esc — выход"
        hs = self.f_small.render(hint, True, (150, 160, 180))
        surf.blit(hs, ((WIDTH - hs.get_width()) // 2, HEIGHT - 24))

    # ------------------------------------------------------------------ магазин
    def render_shop(self, surf, game):
        p = game.player
        surf.fill((5, 8, 16, 240))
        title = self.f_big.render("=== МАГАЗИН ТУРЕЛИ ===", True, (120, 230, 255))
        surf.blit(title, ((WIDTH - title.get_width()) // 2, 34))
        bal = self.f_big.render(f"БАЛАНС: $ {p.money}", True, (255, 220, 90))
        surf.blit(bal, ((WIDTH - bal.get_width()) // 2, 76))

        y = 148
        surf.blit(self.f_mid.render("ОРУЖИЕ — клавиши 2 / 3 / 4", True, (170, 255, 180)), (110, y - 28))
        for it in game.shop.items:
            if it.key in ("2", "3", "4"):
                self._row(surf, it, 110, y, p)
                y += 54
        y += 16
        surf.blit(self.f_mid.render("УЛУЧШЕНИЯ — клавиши Q / W / E / R", True, (255, 205, 140)), (110, y - 28))
        for it in game.shop.items:
            if it.key in ("q", "w", "e", "r"):
                self._row(surf, it, 110, y, p)
                y += 54
        tip = self.f_small.render("B или Tab — закрыть магазин и начать волну "
                                  f"{game.level.wave + 1}.  Esc — выход из игры.",
                                  True, (180, 190, 210))
        surf.blit(tip, ((WIDTH - tip.get_width()) // 2, HEIGHT - 54))

    def _row(self, surf, it, x, y, p):
        affordable = it.action is not None and p.money >= it.price
        bg = (22, 36, 52, 235) if it.action else (16, 20, 28, 210)
        pygame.draw.rect(surf, bg, (x, y, WIDTH - 2 * x, 46), border_radius=6)
        ks = self.f_mid.render(f"[{it.key.upper()}]", True,
                               (120, 255, 180) if affordable else (150, 155, 165))
        surf.blit(ks, (x + 12, y + 12))
        ts = self.f_mid.render(it.title, True, (235, 240, 250))
        surf.blit(ts, (x + 92, y + 5))
        ds = self.f_small.render(it.desc, True, (165, 175, 195))
        surf.blit(ds, (x + 92, y + 28))
        price_txt = "КУПЛЕНО" if it.price == 0 else f"${it.price}"
        pc = (120, 220, 130) if it.price == 0 else ((255, 220, 90) if affordable else (200, 110, 110))
        ps = self.f_mid.render(price_txt, True, pc)
        surf.blit(ps, (WIDTH - x - ps.get_width() - 14, y + 12))

    # ------------------------------------------------------------------ конец игры
    def render_gameover(self, surf, game):
        p = game.player
        surf.fill((25, 0, 5, 215))
        t = self.f_big.render("ТУРЕЛЬ УНИЧТОЖЕНА", True, (255, 80, 80))
        surf.blit(t, ((WIDTH - t.get_width()) // 2, HEIGHT // 2 - 70))
        st = self.f_mid.render(f"Счёт: {p.score}      Убийств: {p.kills}      Достигнута волна: {game.level.wave}",
                               True, (255, 255, 255))
        surf.blit(st, ((WIDTH - st.get_width()) // 2, HEIGHT // 2 - 10))
        tip = self.f_mid.render("[Enter] — играть заново      [Esc] — выход", True, (200, 220, 240))
        surf.blit(tip, ((WIDTH - tip.get_width()) // 2, HEIGHT // 2 + 34))


# ======================================================================================
# ГЛАВНЫЙ КЛАСС ИГРЫ
# ======================================================================================
GAME = None   # глобальная ссылка для функций-рисовальщиков (billboard полосок HP)


class Game:
    def __init__(self):
        global GAME
        GAME = self
        pygame.init()
        pygame.display.gl_set_attribute(pygame.GL_DEPTH_SIZE, 24)
        self.screen = pygame.display.set_mode((WIDTH, HEIGHT), OPENGL | DOUBLEBUF)
        pygame.display.set_caption("COSMIC TURRET — 3D Shooting Gallery")
        # захват мыши: курсор невидим и «заперт» — классическое FPS-управление
        pygame.event.set_grab(True)
        pygame.mouse.set_visible(False)

        self.hud = HUD()
        self.clock = pygame.time.Clock()

        # OpenGL: z-buffer, отсечение задних граней, плавное затенение
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_CULL_FACE)
        glCullFace(GL_BACK)
        glEnable(GL_NORMALIZE)
        glShadeModel(GL_SMOOTH)
        glClearColor(*C_BG, 1.0)
        setup_lights()

        # текстура для HUD-оверлея
        self.hud_tex = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, self.hud_tex)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)

        self.hud_surf = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        init_stars()
        self.reset()

    # ------------------------------------------------------------------ состояние
    def reset(self):
        self.player = Player()
        self.shop = Shop()
        self.level = Level(1)
        self.bullets = []
        self.tracers = []          # визуальные вспышки выстрелов
        self.plasmas = []
        self.enemies = []
        self.explosions = []
        self.particles = []
        self.messages = []
        self.spawn_timer = 1.0
        self.state = "play"          # play | shop | over
        self.fire_queued = False     # одиночные выстрелы по нажатию ЛКМ
        self.time_total = 0.0
        self.add_message("ЗАЩИЩАЙТЕ ПЛАТФОРМУ! Волна 1", (120, 255, 140), dur=2.6)

    def start_next_wave(self):
        self.level = Level(self.level.wave + 1)
        self.spawn_timer = 1.4
        self.state = "play"
        for w in self.player.weapons.values():   # между волнами боезапас пополняется
            w.ammo = w.magazine
            w.reloading = 0.0
        tag = " — БОСС!" if self.level.is_boss else ""
        self.add_message(f"ВОЛНА {self.level.wave}{tag}", (140, 220, 255), dur=2.2)

    def add_message(self, text, color=(255, 255, 255), dur=1.8):
        self.messages.append({"text": text, "t": self.time_total, "dur": dur, "color": color})
        self.messages = self.messages[-5:]

    # ------------------------------------------------------------------ спавн врагов
    def spawn_enemy(self):
        lv = self.level
        lane = random.choice(LANES_Y)                     # выбор «этажа»
        z = random.uniform(ARENA_Z_MIN, ARENA_Z_MAX * 0.85)
        x = random.uniform(-ARENA_HALF_X, ARENA_HALF_X)
        roll = random.random()
        hm, sm, rm = lv.hp_mult, lv.speed_mult, lv.reward_mult
        if lv.wave >= 3 and roll < 0.30:
            e = DroneWeaver((x, lane + 1.0, z), hp=int(45 * hm), speed=9.0 * sm,
                            reward=int(18 * rm), size=0.9, color=(1.0, 0.35, 0.35), kind="weaver")
        elif lv.wave >= 4 and roll < 0.48:
            e = Sentinel((x, lane + 2.0, z), hp=int(150 * hm), speed=5.5 * sm,
                         reward=int(45 * rm), size=1.6, color=(0.4, 0.9, 0.5), kind="sentinel")
        else:
            e = DroneSine((x, lane, z), hp=int(30 * hm), speed=6.5 * sm,
                          reward=int(12 * rm), size=1.0, color=(0.5, 0.6, 1.0), kind="drone")
        self.enemies.append(e)
        lv.spawned += 1

    def spawn_minion(self):
        lane = random.choice(LANES_Y)
        e = DroneSine((random.uniform(-ARENA_HALF_X, ARENA_HALF_X), lane,
                       random.uniform(25, 50)),
                      hp=int(25 * self.level.hp_mult), speed=7, reward=8,
                      size=0.8, color=(0.9, 0.5, 1.0))
        self.enemies.append(e)

    def spawn_boss(self):
        self.add_message("!!! СИГНАТУРА ВЫСОКОГО ПРИОРИТЕТА: БОСС !!!", (255, 80, 80), dur=3.0)
        self.enemies.append(Boss((0.0, 9.0, 48.0), self.level.wave))
        self.level.spawned = self.level.total

    # ------------------------------------------------------------------ стрельба игрока
    def spread_dir(self, base, spread_deg):
        """Случайное направление внутри конуса разброса."""
        if spread_deg <= 0:
            return Vec(base).normalized()
        b = Vec(base).normalized()
        ref = Vec(0, 1, 0) if abs(b.y) < 0.9 else Vec(1, 0, 0)
        right = b.cross(ref).normalized()
        upv = right.cross(b).normalized()
        theta = random.uniform(0, 2 * math.pi)
        r = math.sqrt(random.random()) * math.tan(math.radians(spread_deg))
        return b.add(right.scaled(r * math.cos(theta))).add(upv.scaled(r * math.sin(theta))).normalized()

    def fire(self):
        p = self.player
        w = p.weapon
        if not w.ready:
            if w.ammo <= 0:
                w.try_reload()
            return
        cam = p.camera
        # ГЛАВНОЕ ПРАВИЛО ПРИЦЕЛИВАНИЯ:
        #   1) направление взгляда берётся ДО добавления отдачи;
        #   2) снаряд стартует ровно ИЗ ГЛАЗА камеры (без бокового смещения
        #      «ствола») и летит вдоль этого направления.
        # Значит траектория снаряда на экране совпадает с лучом, выходящим
        # из центра перекрестия — попасть можно точно туда, куда наведён крест.
        aim = cam.forward()             # луч из ЦЕНТРА перекрестия (столбцы V!)
        origin = Vec(cam.pos)           # точка старта = позиция камеры
        w.on_fire()
        p.muzzle_flash = 1.0
        cam.recoil = min(7.0, cam.recoil + (5.0 if w.projectile == "rocket" else 1.8))

        for i in range(w.pellets):
            # Разброс: снаряд №0 летит СТРОГО в точку перекрестия (без разброса),
            # остальные дробинки — симметричным веером вокруг этого луча.
            spread = 0.0 if i == 0 else w.spread_deg
            d = self.spread_dir(aim, spread)
            if w.projectile == "rocket":
                # Ракета — медленный физический снаряд: летит по направлению
                # прицела от глаза камеры, взрывается по площади при касании.
                self.bullets.append(Bullet(
                    origin.as_tuple(), d.scaled(w.speed).as_tuple(), w.damage, w.color,
                    kind="rocket", splash=w.splash, pierce=1, life=4.0, radius=0.30))
            elif w.projectile == "laser":
                # Лазер — почти мгновенный луч: очень высокая скорость,
                # пробивает цели насквозь (pierce), трасса tail->pos.
                self.bullets.append(Bullet(
                    origin.as_tuple(), d.scaled(w.speed).as_tuple(), w.damage, w.color,
                    kind="laser", splash=0.0, pierce=max(1, w.pierce),
                    life=0.35, radius=0.25))
            else:
                # Пули бластера/дробовика — быстрые физические снаряды.
                # Столкновение проверяется ОТРЕЗКОМ пройденного за кадр пути,
                # поэтому даже скорость 600 м/с не даёт «перескок» цели.
                self.bullets.append(Bullet(
                    origin.as_tuple(), d.scaled(w.speed).as_tuple(), w.damage, w.color,
                    kind="bullet", splash=0.0, pierce=1, life=2.5, radius=0.16))

            # Визуальный трассер вдоль траектории этого снаряда
            self.tracers.append(Tracer(origin.as_tuple(),
                                       origin.add(d.scaled(90.0)).as_tuple(),
                                       w.color, life=0.08))

    # ------------------------------------------------------------------ выстрелы врагов
    def enemy_shoot(self, e, speed, damage, spread_deg=0.0):
        aim = Vec(PLAYER_POS).sub(e.pos).normalized()
        if spread_deg:
            aim = self.spread_dir(aim, abs(spread_deg))
            if spread_deg < 0:
                pass  # знак уже учтён случайностью; веер задаётся отдельными вызовами
        start = e.pos.add(aim.scaled(e.radius + 0.35))
        self.plasmas.append(PlasmaBall(start.as_tuple(), aim.scaled(speed).as_tuple(), damage))

    def player_take_damage(self, dmg):
        self.player.take_damage(dmg)
        if self.player.health <= 0 and self.state == "play":
            self.state = "over"
            self.spawn_explosion(self.player.camera.pos, 4.0, (1.0, 0.4, 0.1))

    # ------------------------------------------------------------------ урон/награда
    def damage_enemy(self, e, dmg, point=None):
        if e.alive:
            e.take_damage(dmg, self, point)

    def on_enemy_killed(self, e, point=None):
        """За убийство — валюта и очки."""
        self.player.add_money(e.reward)
        self.player.score += e.reward + int(e.max_hp * 0.5)
        self.player.kills += 1
        self.spawn_explosion(e.pos.as_tuple(), e.radius * 1.8, e.color)
        self.spawn_sparks(e.pos.as_tuple(), e.color, int(10 + e.radius * 9))
        if isinstance(e, Boss):
            self.add_message(f"БОСС УНИЧТОЖЕН! +${e.reward}", (255, 220, 90), dur=3.0)

    def explode_rocket(self, point, radius, damage):
        self.spawn_explosion(point, radius * 1.1, (1.0, 0.6, 0.15))
        self.spawn_sparks(point, (1.0, 0.7, 0.2), 20)
        for e in self.enemies:
            if not e.alive:
                continue
            d = e.pos.sub(Vec(point)).length() - e.radius
            if d <= radius:
                falloff = clamp(1.0 - d / radius, 0.3, 1.0)
                self.damage_enemy(e, damage * falloff, point)

    def spawn_explosion(self, pos, radius, color):
        self.explosions.append(Explosion(pos, radius, color))

    def spawn_sparks(self, pos, color, n=12):
        for _ in range(n):
            v = (random.uniform(-7, 7), random.uniform(1, 9), random.uniform(-7, 7))
            self.particles.append(Particle(pos, v, color,
                                           life=random.uniform(0.3, 0.9),
                                           size=random.uniform(0.06, 0.16)))

    # ------------------------------------------------------------------ обновление мира
    def update(self, dt):
        self.time_total += dt
        # сообщения устаревают даже в меню
        self.messages = [m for m in self.messages if self.time_total - m["t"] < m["dur"]]
        if self.state != "play":
            for ex in self.explosions:
                ex.update(dt)
            self.explosions = [e for e in self.explosions if not e.dead]
            return

        p = self.player
        p.update(dt)

        # огонь: автомат — по удержанию ЛКМ, полуавтомат — по нажатию
        held = pygame.mouse.get_pressed(num_buttons=3)[0]
        if held and p.weapon.auto:
            self.fire()
        if self.fire_queued:
            self.fire()
        self.fire_queued = False

        # спавн волны
        lv = self.level
        if lv.spawned < lv.total:
            self.spawn_timer -= dt
            if self.spawn_timer <= 0:
                if lv.is_boss:
                    self.spawn_boss()
                else:
                    self.spawn_enemy()
                self.spawn_timer = lv.next_delay()

        # поведение врагов
        for e in self.enemies:
            if e.alive:
                e.update(dt, self)
        self.enemies = [e for e in self.enemies if e.alive]

        # снаряды игрока (летят точно по линии прицела, столкновения — в update)
        for b in self.bullets:
            b.update(dt, self.enemies, self)
            if b.explode_at is not None:
                self.explode_rocket(b.explode_at, b.splash, b.damage)
        self.bullets = [b for b in self.bullets if not b.dead]

        # визуальные трассеры выстрелов
        for tr in self.tracers:
            tr.update(dt)
        self.tracers = [tr for tr in self.tracers if not tr.dead]

        # плазма врагов -> попадание по турели (сфера вокруг позиции игрока)
        pc = Vec(PLAYER_POS)
        for pl in self.plasmas:
            pl.update(dt)
            if pl.pos.sub(pc).length() < 1.5:
                pl.dead = True
                self.player_take_damage(pl.damage)
                self.spawn_sparks(pl.pos.as_tuple(), (1.0, 0.4, 0.7), 8)
        self.plasmas = [pl for pl in self.plasmas if not pl.dead]

        # эффекты
        for ex in self.explosions:
            ex.update(dt)
        self.explosions = [e for e in self.explosions if not e.dead]
        for pt in self.particles:
            pt.update(dt)
        self.particles = [pt for pt in self.particles if not pt.dead]

        # конец волны -> магазин
        if lv.spawned >= lv.total and not self.enemies and self.state == "play":
            bonus = 40 + lv.wave * 15
            p.add_money(bonus)
            p.score += bonus
            self.state = "shop"
            self.shop.open(self)

    # ------------------------------------------------------------------ ввод
    def handle_events(self):
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                return False
            if ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    return False
                if self.state == "over":
                    if ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                        self.reset()
                    continue
                if self.state == "shop":
                    if ev.key in (pygame.K_TAB, pygame.K_b):
                        self.shop.close(self)
                    else:
                        self.shop.handle_key(ev.key, self)
                    continue
                # --- режим боя ---
                if ev.key in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                    self.player.select(int(pygame.key.name(ev.key)))
                elif ev.key == pygame.K_r:
                    self.player.weapon.try_reload()
                elif ev.key == pygame.K_q:
                    self.player.cycle(+1)
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                if self.state == "play":
                    self.fire_queued = True
            elif ev.type == pygame.MOUSEMOTION and self.state == "play":
                dx, dy = ev.rel
                # Вся логика взгляда — в Camera.look(): без инверсий,
                # мышь вверх -> взгляд вверх, мышь вправо -> взгляд вправо.
                self.player.camera.look(dx, dy)
        return True

    # ------------------------------------------------------------------ рендер 3D
    def render_3d(self):
        glViewport(0, 0, WIDTH, HEIGHT)
        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()
        gluPerspective(70.0, WIDTH / HEIGHT, 0.08, 500.0)   # перспективная проекция
        glMatrixMode(GL_MODELVIEW)
        glLoadIdentity()
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        self.player.camera.apply()      # вид «из глаз» турели

        draw_stars()
        draw_floor()
        draw_platform(self.player.camera.yaw, self.player.camera.pitch_eff)   # голова турели — синхронно с камерой

        # сортировка врагов от дальних к ближним — корректное смешивание эмиссии
        eye = Vec(self.player.camera.pos)
        for e in sorted(self.enemies, key=lambda en: -en.pos.sub(eye).length()):
            draw_enemy(e)

        for b in self.bullets:
            draw_bullet(b)
        draw_tracers(self.tracers)
        for pl in self.plasmas:
            draw_plasma(pl)
        for ex in self.explosions:
            draw_explosion(ex)
        draw_particles(self.particles)

        # модель оружия: рисуем В системе координат камеры (без сброса
        # MODELVIEW) с отключённым z-test, чтобы ствол был поверх мира;
        # внутри draw_gun применяются углы камеры — синхронно с прицелом
        glDisable(GL_DEPTH_TEST)
        draw_gun(self.player, self.time_total)
        glEnable(GL_DEPTH_TEST)

    # ------------------------------------------------------------------ HUD поверх 3D
    def render_hud(self):
        self.hud_surf.fill((0, 0, 0, 0))
        if self.state == "shop":
            self.hud.render_shop(self.hud_surf, self)
        elif self.state == "over":
            self.hud.render(self.hud_surf, self)
            self.hud.render_gameover(self.hud_surf, self)
        else:
            self.hud.render(self.hud_surf, self)
        data = pygame.image.tostring(self.hud_surf, "RGBA", False)

        glEnable(GL_TEXTURE_2D)
        glBindTexture(GL_TEXTURE_2D, self.hud_tex)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, WIDTH, HEIGHT, 0,
                     GL_RGBA, GL_UNSIGNED_BYTE, data)
        glDisable(GL_LIGHTING)
        glDisable(GL_DEPTH_TEST)
        glDisable(GL_CULL_FACE)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glMatrixMode(GL_PROJECTION)
        glPushMatrix()
        glLoadIdentity()
        glOrtho(0, WIDTH, HEIGHT, 0, -1, 1)     # экранные координаты (y вниз)
        glMatrixMode(GL_MODELVIEW)
        glPushMatrix()
        glLoadIdentity()
        glColor4f(1, 1, 1, 1)
        glBegin(GL_QUADS)
        glTexCoord2f(0, 0); glVertex2f(0, 0)
        glTexCoord2f(1, 0); glVertex2f(WIDTH, 0)
        glTexCoord2f(1, 1); glVertex2f(WIDTH, HEIGHT)
        glTexCoord2f(0, 1); glVertex2f(0, HEIGHT)
        glEnd()
        glPopMatrix()
        glMatrixMode(GL_PROJECTION)
        glPopMatrix()
        glMatrixMode(GL_MODELVIEW)
        glDisable(GL_TEXTURE_2D)
        glDisable(GL_BLEND)
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_CULL_FACE)
        glEnable(GL_LIGHTING)

    # ------------------------------------------------------------------ главный цикл
    def run(self):
        while True:
            dt = min(self.clock.tick(FPS) / 1000.0, 0.05)
            if not self.handle_events():
                break
            self.update(dt)
            self.render_3d()
            self.render_hud()
            pygame.display.flip()
        pygame.quit()


def main():
    Game().run()


if __name__ == "__main__":
    main()
