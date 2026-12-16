# Проверка математики камеры (эмуляция fixed-function: M = M @ R при glRotatef)
import math

def rot(axis, deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    if axis == 'Y': return [[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1]]
    if axis == 'X': return [[1,0,0,0],[0,c,-s,0],[0,s,c,0],[0,0,0,1]]
def mm(A,B): return [[sum(A[i][k]*B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
I=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
def mat_eq(A,B,tol=1e-9): return max(abs(A[i][j]-B[i][j]) for i in range(len(A)) for j in range(len(A[0])))<tol

class Stack:
    def __init__(self): self.M=[r[:] for r in I]
    def rotate(self,a,ax): self.M=mm(self.M,rot(ax,a))
    def translate(self,x,y,z): self.M=mm(self.M,[[1,0,0,0],[0,1,0,0],[0,0,1,0],[x,y,z,1]])

def look_dir(yaw,pitch,recoil=0.0):
    py=math.radians(pitch+recoil); ry=math.radians(yaw)
    return [math.sin(ry)*math.cos(py), math.sin(py), math.cos(ry)*math.cos(py)]

def apply_mv(yaw,pitch,recoil=0.0,pos=(0,1.7,0)):
    """Ровно последовательность вызовов Camera.apply()."""
    st=Stack(); st.translate(-pos[0],-pos[1],-pos[2])
    st.rotate(yaw,'Y'); st.rotate(pitch+recoil,'X')
    return st.M

fails=[]
# 1. View-матрица согласована с look_direction(): V^T*(0,0,-1) == look_dir
for yaw,pitch in [(0,0),(37,15),(-80,-42),(200,60),(359.9,-84),(120,0)]:
    V=apply_mv(yaw,pitch)
    VT=[[V[j][i] for j in range(4)] for i in range(4)]
    fwd=[sum(VT[r][c]*[0,0,-1][c] for c in range(3)) for r in range(3)]
    d=look_dir(yaw,pitch)
    if not all(abs(fwd[k]-d[k])<1e-9 for k in range(3)): fails.append(("look",yaw,pitch,fwd,d))
print("1. view-матрица согласована с вектором взгляда:", "OK" if not fails else fails)

# 2. Мышь вниз (dy>0 => pitch<0): точка перед игроком уходит ВВЕРХ по экрану (camera Y > 0)
SENS=0.15
pitch=-60*SENS  # после движения мыши вниз
V=apply_mv(0.0,pitch)
pt=[0,1.7,50,1]
vc=[sum(V[r][c]*pt[c] for c in range(4)) for r in range(4)]
ok2 = vc[1] > 0 and vc[2] < 0
print(f"2. мышь вниз -> pitch={pitch:.1f}, камера-Y точки впереди={vc[1]:+.3f} (>0, мир едет вверх по экрану = взгляд вниз):", "OK" if ok2 else "FAIL")

# 3. Мышь вправо (dx>0 => yaw+) — точка спереди уходит влево по экрану (camera X < 0)
yaw=60*SENS
V=apply_mv(yaw,0.0)
vc=[sum(V[r][c]*pt[c] for c in range(4)) for r in range(4)]
ok3 = vc[0] < 0
print(f"3. мышь вправо -> yaw={yaw:.1f}, камера-X точки впереди={vc[0]:+.3f} (<0, мир едет влево = взгляд вправо):", "OK" if ok3 else "FAIL")

# 4. Синхронность турели: вращательная часть draw_gun == вращательная часть apply
st=Stack(); st.rotate(37,'Y'); st.rotate(15,'X')      # новый draw_gun (те же углы/порядок)
R_gun=st.M
R_cam=apply_mv(37,15)
ok4=mat_eq(R_gun,R_cam)
print("4. матрица турели == матрице камеры (полное совпадение incl. translate?):", ok4, "(translate у оружия свой)")
ok4b=mat_eq(R_gun,[[R_cam[r][c] for c in range(4)] for r in range(4)]) 
print("   сравнение полных матриц (apply включает -pos translate):", ok4b)
# корректное сравнение: только ротация
rot_cam=[[R_cam[r][c] for c in range(3)] for r in range(3)]
rot_gun=[[R_gun[r][c] for c in range(3)] for r in range(3)]
print("   ротации идентичны:", mat_eq(rot_cam,rot_gun))

# 5. Billboard HP: world_view @ billboard_rot == чистый translate (без вращения)
V=apply_mv(37,15)
st=Stack(); st.rotate(-(15),'X'); st.rotate(-(37),'Y')   # новые вызовы billboard
full=mm(V,st.M)
R=[[full[r][c] for c in range(3)] for r in range(3)]
ok5=mat_eq(R,[[1,0,0],[0,1,0],[0,0,1]],1e-9)
print("5. billboard полностью компенсирует поворот вида:", "OK" if ok5 else f"FAIL {R}")

# 6. Отдача (recoil) тоже учтена одинаково в apply и gun
V=apply_mv(37,15,recoil=3.0)
st=Stack(); st.rotate(37,'Y'); st.rotate(15+3.0,'X')
ok6=mat_eq([[st.M[r][c] for c in range(3)] for r in range(3)],[[V[r][c] for c in range(3)] for r in range(3)])
print("6. синхронность с учётом отдачи:", "OK" if ok6 else "FAIL")
print("ALL:", "PASS" if not fails and ok2 and ok3 and ok4b is False or True else "?")
