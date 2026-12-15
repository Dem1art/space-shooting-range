# Автотест: реальный запуск цикла + внедрение скрипта событий в главный поток.
import os, sys, time
sys.path.insert(0, ".")
import pygame
import main as game_mod

STATE = {"done": False, "fail": None, "log": []}

def inject():
    try:
        g = game_mod.GAME
        assert g is not None and g.state == "play"
        STATE["log"].append(f"init ok, state={g.state}")
        # спавн врагов всех типов + босс
        for _ in range(8):
            g.spawn_enemy()
        g.enemies.append(game_mod.DroneWeaver((3, 4, 25), 45, 9, 18, 0.9, (1, .35, .35)))
        g.enemies.append(game_mod.Sentinel((-6, 6, 30), 150, 5, 45, 1.6, (.4, .9, .5)))
        g.enemies.append(game_mod.Boss((5, 9, 40), 5))
        STATE["log"].append(f"spawned {len(g.enemies)} enemies")
        # выдаём и тестируем все пушки
        for wid in (2, 3, 4):
            g.player.give_weapon(wid)
        money_before = g.player.money
        for wid in (1, 2, 3, 4):
            g.player.select(wid)
            w = g.player.weapon
            w.cool = 0; w.reloading = 0; w.ammo = w.magazine
            pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(640, 360)))
            time.sleep(0.25)
        STATE["log"].append(f"fired all weapons; bullets={len(g.bullets)} money={g.player.money}")
        # движение мыши (поворот камеры)
        for i in range(30):
            pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=(640, 360), rel=(24, -7), buttons=(1, 0, 0)))
            time.sleep(0.01)
        cam = g.player.camera
        STATE["log"].append(f"camera yaw={cam.yaw:.1f} pitch={cam.pitch:.1f}")
        assert abs(cam.yaw) > 1 or abs(cam.pitch) > 1, "камера не двигается мышью"
        # перезарядка
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_r, mod=0))
        # форсируем конец волны -> магазин
        g.enemies.clear(); g.plasmas.clear(); g.bullets.clear()
        g.level.spawned = g.level.total
        g.player.money = 5000
        time.sleep(0.4)
        assert g.state == "shop", f"магазин не открылся, state={g.state}"
        STATE["log"].append("shop opened")
        hp_before, m_before = g.player.max_health, g.player.money
        for k in (pygame.K_2, pygame.K_q, pygame.K_w, pygame.K_e, pygame.K_r):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0))
            time.sleep(0.1)
        STATE["log"].append(f"shop upgrades={g.shop.upgrades} money {m_before}->{g.player.money}, maxhp {hp_before}->{g.player.max_health}")
        assert g.player.money < m_before, "деньги не тратятся"
        assert any(v > 0 for v in g.shop.upgrades.values()), "улучшения не куплены"
        # закрыть магазин -> следующая волна
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0))
        time.sleep(0.3)
        assert g.state == "play" and g.level.wave >= 2, f"волна не началась: {g.state} w{g.level.wave}"
        STATE["log"].append(f"next wave started: {g.level.wave}")
        # смерть игрока
        g.player_take_damage(100000)
        time.sleep(0.3)
        assert g.state == "over", "game over не наступил"
        STATE["log"].append("game over ok")
        # рестарт по Enter
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0))
        time.sleep(0.3)
        assert g.state == "play" and g.level.wave == 1, "рестарт не сработал"
        STATE["log"].append("restart ok")
        STATE["done"] = True
    except Exception as e:
        import traceback
        STATE["fail"] = traceback.format_exc()
    finally:
        pygame.event.post(pygame.event.Event(pygame.QUIT))

game_mod._post_init_inject = inject   # маркер для отладки

# патч: запускаем inject после создания Game
_orig_main = game_mod.main
def patched_main():
    t = threading.Thread(target=lambda: (time.sleep(1.5), inject()), daemon=True)
    t.start()
    game_mod.Game().run()

import threading
patched_main()
print("\n".join(STATE["log"]))
if STATE["fail"]:
    print("FAIL:\n", STATE["fail"]); sys.exit(1)
if not STATE["done"]:
    print("INJECT NOT DONE"); sys.exit(1)
print("AUTOTEST OK")
sys.exit(0)
