# Долгий прогон: 30 секунд реального времени с активной стрельбой (проверка стабильности/FPS)
import sys, time, threading
sys.path.insert(0, ".")
import pygame
import main as game_mod

def inject():
    t0 = time.time()
    frames_seen = [0]
    while time.time() - t0 < 30:
        g = game_mod.GAME
        if g is None:
            time.sleep(0.2); continue
        # постоянно стреляем и крутим камеру
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(640, 360)))
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=(640, 360), rel=(15, -4), buttons=(1, 0, 0)))
        # если магазин открылся — покупаем что можем и закрываем
        if g.state == "shop":
            for k in (pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_q, pygame.K_w):
                pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0))
                time.sleep(0.05)
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0))
        if g.state == "over":
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0))
        time.sleep(0.05)
    g = game_mod.GAME
    print(f"LONGRUN state={g.state} wave={g.level.wave} score={g.player.score} kills={g.player.kills} money={g.player.money} hp={g.player.health:.0f}")
    assert g.level.wave >= 2 or g.player.kills > 0, "враги не умирают/волны не проходят"
    pygame.event.post(pygame.event.Event(pygame.QUIT))
    print("LONGRUN OK")

t = threading.Thread(target=inject, daemon=True)
t.start()
game_mod.Game().run()
t.join(timeout=10)
