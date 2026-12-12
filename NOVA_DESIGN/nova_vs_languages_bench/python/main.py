import sys
w=sys.argv[1]
def fib(n): return n if n<2 else fib(n-1)+fib(n-2)
if w=="fib": print(fib(35))
if w=="floatsum":
    n=1000000; xs=[i*0.5 for i in range(n)]; s=0.0
    for r in range(50):
        for x in xs: s+=x*x*0.000001
    print("%.2f"%s)
if w=="dict":
    n=500000; d={}
    for i in range(n): d["k"+str(i)]=i
    s=0
    for i in range(n): s+=d["k"+str(i)]
    print(s)
if w=="strcat":
    s=""
    for i in range(200000): s+="x"
    print(len(s))
if w=="structs":
    class P:
        __slots__=("x","y")
        def __init__(s,x,y): s.x=x; s.y=y
    def add(a,b): return P(a.x+b.x,a.y+b.y)
    p=P(0.0,0.0); d=P(1.0,2.0)
    for i in range(20000000): p=add(p,d)
    print(p.x+p.y)
if w=="generic":
    def add(a,b): return a+b
    print(add(1.5,2.5)); s=0
    for i in range(20000000): s=add(s,i)
    print(s)
