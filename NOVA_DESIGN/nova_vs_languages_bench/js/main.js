const w=process.argv[2];
function fib(n){return n<2?n:fib(n-1)+fib(n-2)}
if(w=="fib")console.log(fib(35));
if(w=="floatsum"){const n=1e6;const xs=new Float64Array(n);for(let i=0;i<n;i++)xs[i]=i*0.5;let s=0;for(let r=0;r<50;r++)for(let i=0;i<n;i++){const x=xs[i];s+=x*x*0.000001}console.log(s.toFixed(2))}
if(w=="dict"){const n=500000;const d=new Map();for(let i=0;i<n;i++)d.set("k"+i,i);let s=0;for(let i=0;i<n;i++)s+=d.get("k"+i);console.log(s)}
if(w=="strcat"){let s="";for(let i=0;i<200000;i++)s+="x";console.log(s.length)}
if(w=="structs"){const add=(a,b)=>({x:a.x+b.x,y:a.y+b.y});let p={x:0,y:0};const d={x:1,y:2};for(let i=0;i<2e7;i++)p=add(p,d);console.log(p.x+p.y)}
if(w=="generic"){const add=(a,b)=>a+b;console.log(add(1.5,2.5));let s=0;for(let i=0;i<2e7;i++)s=add(s,i);console.log(s)}
