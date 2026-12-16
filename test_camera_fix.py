# Математическая проверка: view-матрица (glRotatef(-pitch,X) * glRotatef(-yaw,Y))
# должна быть обратной к матрице направления взгляда камеры.
import math, numpy as np

def rot(axis, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    if axis == 'Y': return np.array([[c,0,s],[0,1,0],[-s,0,c]])
    if axis == 'X': return np.array([[1,0,0],[0,c,-s],[0,s,c]])

def view_matrix(yaw, pitch):
    # порядок вызовов в Camera.apply(): сначала X(-pitch), затем Y(-yaw)
    # финальная матрица = R_y(-yaw) @ R_x(-pitch)? Нет: в OpenGL последние вызовы
    # применяются первыми к вершине: M = first_call_matrix @ ... ; здесь
    # glRotatef(X) вызван раньше glRotatef(Y) => M = R_y(-yaw)?? Проверим оба и выберем согласованный
    return rot('Y', -yaw) @ rot('X', -pitch)   # M = R_y * R_x (X применяется первой к вектору)

def look_dir(yaw, pitch):
    py, ry = math.radians(pitch), math.radians(yaw)
    return np.array([math.sin(ry)*math.cos(py), math.sin(py), math.cos(ry)*math.cos(py)])

for yaw, pitch in [(0,0),(30,20),(-45,-15),(90,10),(200,-60)]:
    V = view_matrix(yaw, pitch)
    fwd_view = V.T @ np.array([0,0,-1.0])   # направление взгляда из view-матрицы
    d = look_dir(yaw, pitch)
    ok = np.allclose(fwd_view, d, atol=1e-6)
    print(f"yaw={yaw:6} pitch={pitch:5}: view-fwd={np.round(fwd_view,3)} look_dir={np.round(d,3)} -> {'OK' if ok else 'MISMATCH'}")
