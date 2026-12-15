import sys, time, threading
sys.path.insert(0, ".")
import pygame
from OpenGL.GL import *
import main as game_mod

def check(tag):
    err = glGetError()
    if err != GL_NO_ERROR:
        print(f"GL ERROR after {tag}: {gluErrorString(err) if True else err}", flush=True)

_orig_run3d = game_mod.Game.render_3d
_orig_runhud = game_mod.Game.render_hud
def run3d(self):
    _orig_run3d(self); check("render_3d")
def runhud(self):
    _orig_runhud(self); check("render_hud")
game_mod.Game.render_3d = run3d
game_mod.Game.render_hud = runhud

def inject():
    t0 = time.time()
    while time.time() - t0 < 25:
        g = game_mod.GAME
        if g is None:
            time.sleep(0.1); continue
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(640,360)))
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=(640,360), rel=(15,-4), buttons=(1,0,0)))
        if g.state == "shop":
            for k in (pygame.K_2, pygame.K_q):
                pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=k, mod=0)); time.sleep(0.03)
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_TAB, mod=0))
        if g.state == "over":
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0))
        time.sleep(0.05)
    print("DIAG LOOP DONE", flush=True)
    pygame.event.post(pygame.event.Event(pygame.QUIT))

t = threading.Thread(target=inject, daemon=True); t.start()
game_mod.Game().run()
print("DIAG EXITED CLEAN")
