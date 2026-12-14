use std::collections::HashMap;
fn fib(n:i64)->i64{if n<2{n}else{fib(n-1)+fib(n-2)}}
#[derive(Clone,Copy)] struct P{x:f64,y:f64}
fn padd(a:P,b:P)->P{P{x:a.x+b.x,y:a.y+b.y}}
fn add<T:std::ops::Add<Output=T>>(a:T,b:T)->T{a+b}
fn main(){let w=std::env::args().nth(1).unwrap();match w.as_str(){
"fib"=>println!("{}",fib(35)),
"floatsum"=>{let n=1000000;let xs:Vec<f64>=(0..n).map(|i|i as f64*0.5).collect();let mut s=0.0;for _ in 0..50{for &x in &xs{s+=x*x*0.000001;}}println!("{:.2}",s)}
"dict"=>{let n=500000;let mut d=HashMap::new();for i in 0..n{d.insert(format!("k{}",i),i as i64);}let mut s=0i64;for i in 0..n{s+=d[&format!("k{}",i)];}println!("{}",s)}
"strcat"=>{let n:usize=std::env::args().nth(2).map_or(200000,|a|a.parse().unwrap());let mut s=String::new();for _ in 0..n{s+="x";}println!("{}",s.len())}
"structs"=>{let mut p=P{x:0.0,y:0.0};let d=P{x:1.0,y:2.0};for _ in 0..20000000{p=padd(p,d);}println!("{:.1}",p.x+p.y)}
"generic"=>{println!("{}",add(1.5,2.5));let mut s=0i64;for i in 0..20000000i64{s=add(s,i);}println!("{}",s)}
"chan"=>{let(tx,rx)=std::sync::mpsc::channel::<i64>();let(otx,orx)=std::sync::mpsc::channel::<i64>();
 let p=std::thread::spawn(move||{for i in 0..1000000{tx.send(i).unwrap();}tx.send(-1).unwrap();});
 let c=std::thread::spawn(move||{let mut s=0;loop{let v=rx.recv().unwrap();if v==-1{break;}s+=v;}otx.send(s).unwrap();});
 println!("{}",orx.recv().unwrap());p.join().unwrap();c.join().unwrap();}
_=>{}}}
