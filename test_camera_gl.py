# Проверка на реальном OpenGL: конвейер camera.apply() + gluPerspective через pygame-окно.
import os, math, ctypes
os.environ['SDL_VIDEODRIVER'] = 'dummy'
import pygame
from pygame.locals import *
import OpenGL; OpenGL.ERROR_CHECKING = 0
from OpenGL.GL import *
from OpenGL.GLU import gluPerspective

pygame.init()
pygame.display.set_mode((1280, 720), DOUBLEBUF | OPENGL)
glMatrixMode(GL_PROJECTION); glLoadIdentity(); gluPerspective(70.0, 1280/720, 0.08, 500.0)
Pm = (GLfloat*16)(); glGetFloatv(GL_PROJECTION_MATRIX, Pm)
P = [[Pm[c*4+r] for c in range(4)] for r in range(4)]

def rot(axis, deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    if axis == 'Y': return [[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1]]
    if axis == 'X': return [[1,0,0,0],[0,c,-s,0],[0,s,c,0],[0,0,0,1]]

def matmul(A,B): return [[sum(A[i][k]*B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]

def get_mv():
    MV = (GLfloat*16)(); glGetFloatv(GL_MODELVIEW_MATRIX, MV)
    return [[MV[c*4+r] for c in range(4)] for r in range(4)]

def screen_x(M, pt):
    v = [sum(M[r][c]*[pt[0],pt[1],pt[2],1][c] for c in range(4)) for r in range(4)]
    p = [sum(P[r][c]*v[c] for c in range(4)) for r in range(4)]
    return p[0]/p[3]

def apply_new(pitch, yaw):   # исправленный Camera.apply (без translate)
    glRotatef(-pitch, 1, 0, 0); glRotatef(-yaw, 0, 1, 0)

ok_all = True
for pitch, yaw, label in [(0,0,'zero'), (0,90,'yaw=90'), (20,0,'pitch=20'), (-30,45,'mixed')]:
    glMatrixMode(GL_MODELVIEW); glLoadIdentity()
    apply_new(pitch, yaw)
    M = get_mv()
    ref = matmul(rot('X', -pitch), rot('Y', -yaw))
    same = all(abs(M[r][c]-ref[r][c]) < 1e-5 for r in range(4) for c in range(4))
    ok_all &= same
    print(f"{label}: GL matrix == R_x(-pitch)@R_y(-yaw): {same}")

# Эмуляция движения мыши: dy>0 = мышь ВНИЗ -> взгляд должен идти ВНИЗ
SENS = 0.15
class CamSim:
    def __init__(self): self.yaw=0.0; self.pitch=0.0
    def mouse(self, dx, dy):
        self.yaw = (self.yaw + dx*SENS) % 360.0
        self.pitch = max(-85.0, min(85.0, self.pitch - dy*SENS))
    def screen_of(self, pt):
        glMatrixMode(GL_MODELVIEW); glLoadIdentity()
        glTranslatef(0,-1.7,0)
        glRotatef(-self.pitch, 1,0,0); glRotatef(-self.yaw, 0,1,0)
        return screen_x(get_mv(), pt)

c = CamSim()
base = c.screen_of((0, 2.0, 50))
c.mouse(0, 100)          # мышь вниз
after_down = c.screen_of((0, 2.0, 50))
# точка спереди при взгляде вниз должна уйти ВВЕРХ по экрану (NDC y растёт вверх) — проверим Y
def screen_y(M, pt):
    v = [sum(M[r][c2]*[pt[0],pt[1],pt[2],1][c2] for c2 in range(4)) for r in range(4)]
    p = [sum(P[r][c2]*v[c2] for c2 in range(4)) for r in range(4)]
    return p[1]/p[3]
glMatrixMode(GL_MODELVIEW); glLoadIdentity(); glTranslatef(0,-1.7,0)
glRotatef(-c.pitch,1,0,0); glRotatef(-c.yaw,0,1,0)
y_after = screen_y(get_mv(), (0,2.0,50))
glMatrixMode(GL_MODELVIEW); glLoadIdentity(); glTranslatef(0,-1.7,0)
y_before = screen_y(get_mv(), (0,2.0,50))
print(f"мышь ВНИЗ: pitch={c.pitch:.1f} (отрицательный = вниз). NDC y точки перед игроком: {2.0-1.7:.2f}->... before={y_before:+.3f} after={y_after:+.3f}")
print("взгляд вниз => точка впереди смещается вверх по экрану:", y_after > y_before)
# турель vs камера синхронность: матрица draw_gun == матрица apply
glMatrixMode(GL_MODELVIEW); glLoadIdentity(); apply_new(c.pitch, c.yaw); M1 = get_mv()
glMatrixMode(GL_MODELVIEW); glLoadIdentity()
glRotatef(-c.yaw,0,1,0); glRotatef(-(c.pitch),1,0,0)  # порядок в draw_gun: сначала yaw, потом pitch
M2 = get_mv()
ref_full = matmul(rot('X', -c.pitch), rot('Y', -c.yaw))
gun_ref = matmul(rot('X', -c.pitch), rot('Y', -c.yaw))  # R_y вызван первым => M = R_y? нет...
# последовательные вызовы A затем B => M = A @ B. draw_gun: A=R_y(-yaw), B=R_x(-pitch) => M=R_y@R_x
gun_expected = matmul(rot('Y', -c.yaw), rot('X', -c.pitch))
same2 = all(abs(M2[r][cc]-gun_expected[r][cc])<1e-5 for r in range(4) for cc in range(4))
print(f"draw_gun матрица == R_y(-yaw)@R_x(-pitch): {same2}; равна ли матрице камеры (R_x@R_y)? {M1==M2}")
print("ALL_BASIC_OK", ok_all)
pygame.quit()
