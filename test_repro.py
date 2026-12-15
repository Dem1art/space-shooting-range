import sys, time, threading, ctypes
sys.path.insert(0, ".")
import pygame
from OpenGL.GL import *
import main as game_mod

def inject():
    time.sleep(2.0)
    g = game_mod.GAME
    for i in range(40):
        if g.state == "shop":
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0))
        g.player_take_damage(100000)   # гарантированный game over
        time.sleep(0.15)
        break
    time.sleep(1.0)
    pygame.event.post(pygame.event.Event(pygame.QUIT))

t = threading.Thread(target=inject, daemon=True); t.start()
game_mod.Game().run()
print("REPRO DONE (no crash)")
