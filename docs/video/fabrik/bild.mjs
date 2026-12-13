import {readFileSync as read} from "node:fs";
const {chapters,cues,frames}=JSON.parse(read("../build/fabrik/film.json"));
export {chapters,cues,frames};
const ink="#111e3c",blue="#3b51cf",steel="#526788",cream="#f5f6fb",mint="#88f7d8",teal="#006957",orange="#ffb365",white="#ffffff",red="#b5363a",line="#c0cce1";
const svg=read("mark.svg","utf8").replace(/^[\s\S]*?<svg[^>]*>/,"").replace("</svg>","");
const esc=v=>String(v).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
const rect=(x,y,w,h,f,r=0,c="none",s=2)=>`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${f}" stroke="${c}" stroke-width="${s}"/>`;
const dot=(x,y,r,f,s="none",w=2)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${f}" stroke="${s}" stroke-width="${w}"/>`;
const path=(d,c=ink,w=4,f="none")=>`<path d="${d}" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" fill="${f}"/>`;
const text=(x,y,v,s=40,c=ink,w=500,align="start",mono=false)=>`<text x="${x}" y="${y}" font-family="${mono?"Menlo,monospace":"Helvetica Neue,sans-serif"}" font-size="${s}" font-weight="${w}" text-anchor="${align}" fill="${c}">${esc(v)}</text>`;
const label=(x,y,v,c=blue,s=29,a="start")=>text(x,y,v,s,c,600,a,true);
const mid=(x,y,v,s=48,c=ink,w=600)=>text(x,y,v,s,c,w,"middle");
const group=(x,y,v,k=1,opacity=1)=>`<g transform="translate(${x} ${y}) scale(${k})" opacity="${opacity}">${v}</g>`;
const clamp=x=>Math.min(1,Math.max(0,x));
const ease=t=>1-(1-clamp(t))**3;
const lift=(body,t,delay=0)=>group(0,32*(1-ease((t-delay)*2)),body,1,ease((t-delay)*2));
const logo=(x,y,k=1,c=ink)=>group(x,y,group(0,-40,svg,1.42)+text(67,0,"NATSForge",44,c,700),k);
const iconPath={
  paper:"M-31 -43H10L31 -22V43H-31Z M10 -43V-22H31 M-15 -4H14 M-15 11H14 M-15 26H1",
  pack:"M0 -43L40 -22V22L0 44L-40 22V-22Z M-40 -22L0 0L40 -22 M0 0V44 M-20 -32L20 -11V3",
  test:"M-15 -39H15 M-9 -39V-10L-35 31Q-40 41 -28 41H28Q40 41 35 31L9 -10V-39 M-23 13H23 M6 25H8 M-8 31H-6",
  code:"M-22 -23L-44 0L-22 23 M22 -23L44 0L22 23 M10 -37L-10 37",
  plan:"M-35 -27L-28 -19L-15 -34 M-2 -26H36 M-35 0L-28 8L-15 -7 M-2 1H36 M-35 27L-28 35L-15 20 M-2 28H36",
  gate:"M0 -42L36 -30V-3Q36 26 0 43Q-36 26 -36 -3V-30Z M-17 -2L-5 10L18 -14",
  view:"M-45 0Q0 -62 45 0Q0 62 -45 0Z M-14 0A14 14 0 1 1 14 0A14 14 0 1 1 -14 0",
  route:"M-36 0H-16C5 0 -7 -28 18 -28H38 M-16 0C5 0 -7 28 18 28H38 M25 -41L38 -28L25 -15 M25 15L38 28L25 41",
  search:"M-37 -9A28 28 0 1 1 19 -9A28 28 0 1 1 -37 -9 M13 13L40 40",
  folder:"M-43 -31H-9L0 -20H41V32H-43Z M-42 -9H41",
  lock:"M-29 -6H29V37H-29Z M-19 -6V-21A19 19 0 0 1 19 -21V-6 M0 11V22",
  git:"M-22 -23V24 M-22 -21A8 8 0 1 1 -22 -37A8 8 0 1 1 -22 -21 M-22 40A8 8 0 1 1 -22 24A8 8 0 1 1 -22 40 M-22 12Q22 12 22 -17 M22 -17A8 8 0 1 1 22 -33A8 8 0 1 1 22 -17",
  screen:"M-43 -32H43V21H-43Z M0 21V36 M-17 36H17 M-28 -5H-14L-5 -19L6 8L15 -5H27",
  cross:"M-24 -24L24 24M24 -24L-24 24",
  check:"M-33 0L-11 23L33 -24",
  person:"M-18 -21A18 18 0 1 1 18 -21A18 18 0 1 1 -18 -21 M-36 37Q-36 10 0 10Q36 10 36 37Z"
};
const icon=(x,y,name,k=1,c=ink)=>group(x,y,path(iconPath[name],c,5),k);
const badge=(x,y,name,f=blue,c=white,k=1)=>group(x,y,dot(0,0,81,f)+icon(0,0,name,1.04,c),k);
const files=new Map();
function crop(id,x,y,w,sx,sy,sw,sh){
 if(!files.has(id))files.set(id,read("monitor/"+id+".png").toString("base64"));
 const k=w/sw,h=sh*k;
 return `<defs><clipPath id="window"><rect x="${x}" y="${y}" width="${w}" height="${h}" rx="16"/></clipPath></defs><g clip-path="url(#window)"><image x="${x-sx*k}" y="${y-sy*k}" width="${1920*k}" height="${1200*k}" preserveAspectRatio="none" xlink:href="data:image/png;base64,${files.get(id)}"/></g>`+rect(x,y,w,h,"none",16,"#415078");
}
function header(ch,dark){
 const c=dark?white:ink;
 return logo(98,93,.9,c)+label(1820,89,"0"+(ch+1)+"   /   "+chapters[ch].title,dark?mint:blue,28,"end")+rect(100,136,1720,2,dark?"#3f5275":line);
}
const headline=(s,c=ink,y=295)=>text(100,y,s,74,c,700);
const desc=(x,y,lines,c=steel,size=44)=>lines.map((s,i)=>text(x,y+i*size*1.36,s,size,c,500)).join("");
function machine(t){
 const cols=[["paper",0,0],["plan",1,1],["test",1,-1],["code",2,0],["gate",3,1],["view",3,-1],["pack",4,0]];
 let art="";
 for (const [i,j] of [[0,1],[0,2],[1,3],[2,3],[3,4],[3,5],[4,6],[5,6]]){
   const [,a,b]=cols[i], [,d,e]=cols[j];
   art+=path(`M${a*178} ${b*143}L${d*178} ${e*143}`,"#6986bd",5);
   const p=clamp((t-.35-a*.69)/.76);
   if(p>0&&p<1)art+=dot((a+p)*178,(b+(e-b)*p)*143,10,mint);
 }
 for(const [name,x,y] of cols){
   const f=ease((t-x*.69)*2);
   const side=x==4?mint:x==0?orange:white;
   const body=path("M-73 0L0 -42L73 0V28L0 70L-73 28Z",ink,3,"#405ad6")+
   path("M-73 0L0 -42L73 0L0 42Z",ink,3,side)+path("M0 42V69",ink,3)+
   group(0,-96,dot(0,0,49,ink,side,3)+icon(0,0,name,.66,side));
   art+=group(x*178,y*143+35*(1-f),body,1,.28+.72*f);
 }
 return group(1092,565,art,.94);
}
function title(t,end=false){
 return logo(102,306,2,white)+text(98,506,"Die Software-Fabrik",89,white,700)+
 desc(104,612,end?["Erster Lauf im Monitor","New run  →  research-only"]:["Vom Auftrag zur","geprüften Änderung"],mint,49)+machine(t)+
 label(106,908,end?"NATSForge   /   README.md   /   Schnellstart":"LOKAL    /    PROTOTYP",white,26);
}
function flow(t,nodes,focus=-1,dark=false,step=0.28){
 const dx=nodes.length===2?840:1480/(nodes.length-1), x0=960-(nodes.length-1)*dx/2;
 let body="";
 for(let j=1;j<nodes.length;j++){
  const a=x0+dx*(j-1), b=a+dx, p=ease((t-j*step)*1.3);
  body+=path(`M${a} 538H${b}`,dark?"#48638a":line,6)+path(`M${a} 538H${a+p*dx}`,dark?mint:blue,6)+dot(a+p*dx,538,11,dark?mint:blue);
 }
 return body+nodes.map(([name,word,detail],j)=>{
   const x=x0+j*dx,active=focus===j||focus<0;
   const f=active?(dark?mint:blue):(dark?"#354976":"#d9e2f6");
   return lift(badge(x,538,name,f,active?(dark?ink:white):(dark?white:steel))+
     mid(x,724,word,49,dark?white:ink)+mid(x,790,detail,34,dark?"#bacbed":steel,500),t,j*step);
 }).join("");
}
function choices(i,t){
 const list=[["plan","Plan","Lösungsweg und Schritte","research-only"],["test","Tests","Fehler reproduzieren","test-only"],["pack","Änderung","Code und Tests prüfen","implement"]];
 return headline("Was soll die Fabrik liefern?")+list.map(([name,a,b,c],j)=>{
  const y=380+j*175, on=i===4+j;
  const item=rect(100,y,1718,150,on?blue:white,22)+icon(190,y+75,name,.83,on?mint:blue)+
    text(293,y+93,a,53,on?white:ink,700)+text(695,y+90,b,40,on?white:steel)+label(1752,y+88,c,on?mint:blue,33,"end");
  return i===3?lift(item,t,j*.16):item;
 }).join("");
}
const stations=["Triage","Researcher","Planner","Tester","Builder","Gate","Reviewer"];
const shapes=["route","search","plan","test","code","gate","view"];
function rail(j,t,enter){
 const left=165,dx=265;
 const pos=j-(enter?1-ease(t*1.7):0);
 return path("M165 280H1755",line,5)+path("M165 280H"+(left+dx*pos),blue,6)+stations.map((s,k)=>{
   const x=left+k*dx,f=k===j?blue:k<j&&k!==1?teal:white;
   return dot(x,280,k===j?35:23,f,k===j?blue:k<j&&k!==1?teal:line,3)+
    (k===j?icon(x,280,shapes[k],.45,white):k===1?mid(x,290,"?",28,steel):k<j?icon(x,280,"check",.33,white):"")+
    mid(x,371,s,34,k===j?blue:steel,k===j?700:500);
 }).join("")+label(430,218,"OPTIONAL",steel,21,"middle");
}
function role(i,t){
 const info={
  15:[0,"Triage","Was für ein Auftrag ist das?","Das Ticket einordnen"],
  16:[0,"Triage","Wie groß ist die Aufgabe?","Ablauf und Budget festlegen"],
  17:[1,"Recherche","Welches Wissen fehlt?","Quellen suchen und Ergebnisse festhalten"],
  18:[2,"Planung","Was muss sich wo ändern?","Betroffene Teile und Schritte beschreiben"],
  21:[3,"Tests","Woran erkennen wir Erfolg?","Erwartetes Verhalten als Test formulieren"],
  22:[3,"Tests","Der Test zeigt die Lücke.","Auf dem alten Stand muss der neue Test scheitern."],
  23:[4,"Umsetzung","Wie lässt sich das Ziel erreichen?","Code in der Arbeitskopie ändern"],
  24:[4,"Umsetzung","Der Maßstab bleibt gleich.","Die festgelegten Tests bleiben unverändert."],
  26:[5,"Gate","Bestehen die Tests?","Den Testbefehl des Projekts ausführen"],
  27:[5,"Gate","Sind die Tests unverändert?","Mit dem festgeschriebenen Stand vergleichen"],
  30:[6,"Review","Wie gut ist die Lösung?","Code und protokollierte Schritte beurteilen"],
  31:[6,"Review","Ist die Änderung angemessen?","Bei offenen Fragen entscheidet der Mensch."]
 }[i];
 const [j,title,q,detail]=info;
 const c=i===22?red:blue;
 return rail(j,t,[17,18,21,23,26,30].includes(i))+
  badge(277,667,i===22?"cross":i===24||i===27?"lock":shapes[j],c,white,1.63)+
  lift(label(500,548,title.toUpperCase(),c,32)+text(494,673,q,q.length>30?66:76,ink,700)+text(499,775,detail,42,steel),t);
}
function logView(i,t){
 const left=247, dx=710;
 let content=headline("Wie wird der Lauf nachvollziehbar?");
 for(const [j,[name,title,event]] of [["code","Builder","file.changed"],["gate","Gate","gate.passed"],["view","Reviewer","review.passed"]].entries()){
  const x=left+j*dx;
  content+=badge(x,480,name,ink,white,.76)+mid(x,615,title,39);
  if(i>=33){
    const p=ease((t-j*.28)/1.3);
    content+=path("M"+x+" 657v128",line,4)+dot(x,657+p*128,11,blue);
    if(i===34) content+=lift(label(x,925,event,blue,32,"middle"),t,j*.37);
  }
 }
 if(i>=33)content+=rect(100,755,1720,103,blue,20)+mid(960,823,"NATS JetStream     /     FACTORY",43,white);
 return content;
}
function seals(i,t){
 const hash="0810db50c276";
 const changed=i===39;
 let content=headline(changed?"Was, wenn sich das Paket ändert?":"Zwei Prüfungen, ein Stand");
 for(const [j,[name,title]] of [["gate","Gate"],["view","Review"],["pack","Paket"]].entries()){
  const x=350+j*610,bad=changed&&j===2;
  content+=lift(badge(x,491,bad?"cross":name,bad?red:teal,white,.90)+mid(x,658,title,48)+
    label(x,756,bad?"abweichend":hash,bad?red:teal,42,"middle"),t,j*.22);
 }
 return content+mid(960,893,changed?"Beispiel  ·  Übernahme gestoppt":"Prüfsumme des aufgezeichneten Laufs, gekürzt",35,changed?red:steel,500);
}
function shot(title,id,cropper,note){
 return headline(title,white)+crop(id,100,380,1720,...cropper)+text(105,916,note,38,mint);
}
function monitor(i,t){
 if(i===2){
  const n=Math.min(3,Math.floor(t/1.12));
  return shot("Der Lauf im Monitor",["live4","live40","live47","finalstatus"][n],[360,554,1540,322],"Overview     /     Aufzeichnung im Zeitraffer");
 }
 if(i===8) return headline("New run",white)+desc(103,510,["Projekt auswählen","und Ticket laden"],mint,48)+crop("newrun",760,404,1030,1390,117,505,133);
 if(i===9) return shot("Das Ticket formulieren","empty",[392,144,1416,371],"Ziel und Grenzen der Änderung beschreiben");
 if(i===11) return headline("Der Orchestrator",white)+desc(103,530,["Er startet und steuert","die einzelnen Stufen."],mint,48)+crop("start",774,406,1015,366,388,796,290);
 if(i===35||i===36) return label(100,297,"MONITOR   /   OVERVIEW",mint)+
   text(94,450,i===35?"Ein echter Lauf":"2 min 05 s",80,white,700)+
   desc(102,580,i===35?["Jede Zeile zeigt","eine Station und","ihre Laufzeit."]:["4 Dateien","84 Ereignisse","0 Reparaturen"],mint,48)+
   crop("timeline",941,175,868,363,133,1045,954);
 if(i===37)return headline("Die Ergebnisse des Laufs",white)+crop("finalstatus",100,360,1720,360,554,1540,322)+
   lift(text(109,878,"107 Tests bestanden",55,mint,700),t)+lift(text(1035,878,"Review bestanden",55,mint,700),t,2.1);
 if(i===40)return shot("Changes    /    Änderungen prüfen","checklist",[370,345,1500,408],"Passt der Umfang zum Ticket?");
 if(i===41)return shot("Dry run    /    Vorschau","preview",[373,396,1500,342],"Die Vorschau lässt das Zielprojekt unverändert.");
 if(i===42)return headline("Apply    /    Übernahme bestätigen",white)+
   desc(105,525,["Geprüfte Dateien ins","Zielprojekt kopieren"],mint,48)+crop("apply",889,430,891,399,969,516,114);
}
function body(i,t){
 const route=["route","Orchestrator","Ablauf steuern"], ticket=["paper","Ticket","Ziel beschreiben"], project=["folder","Zielprojekt","Ausgangsstand"];
 const result=["pack","Paket","Änderung prüfen"];
 if(i===0||i===46)return title(t,i===46);
 if([2,8,9,11,35,36,37,40,41,42].includes(i))return monitor(i,t);
 if(i===1)return headline("Vom Auftrag zum Ergebnis")+flow(t,[ticket,["plan","Agenten","Arbeit aufteilen"],result],-1,false,.65);
 if(i>=3&&i<=6)return choices(i,t);
 if(i===7)return headline("Eine Funktion entwickeln")+flow(t,[ticket,["code","Umsetzung","In der Arbeitskopie"],["gate","Prüfung","Tests und Review"],result],-1,false,.39);
 if(i===10)return headline("Was gehört ins Ticket?")+["Was soll sich ändern?","Was muss erhalten bleiben?","Woran erkennen wir den Erfolg?"].map((s,j)=>
  lift(label(135,465+j*164,"0"+(j+1),j===2?teal:blue,38)+text(275,468+j*164,s,61,j===2?teal:ink,600)+rect(135,516+j*164,1600,2,line),t,j*.42)).join("");
 if(i===12)return headline("Vor dem ersten Agenten")+flow(t,[project,route,["check","Vorprüfung","Testbefehl verfügbar?"]],2);
 if(i===13||i===14)return headline(i===13?"Wo arbeiten die Agenten?":"Was hat sich geändert?")+
  flow(t,[project,[i===13?"folder":"view","Arbeitskopie",i===13?"Eigener Git-Worktree":"Änderungen vergleichen"]],1);
 if([15,16,17,18,21,22,23,24,26,27,30,31].includes(i))return role(i,t);
 if(i===19||i===20){
  const p=ease((t-.1)*.86);
  return headline(i===19?"Jeder Agent hat einen eigenen Prozess.":"Ein Plan verbindet die drei Rollen.")+
    [["plan","Planner"],["test","Tester"],["code","Builder"]].map(([name,v],j)=>{
     const x=343+617*j;
     return rect(x-238,395,476,271,white,20,line)+icon(x,490,name,1.14,blue)+mid(x,608,v,46)+
      (i===20?path("M"+x+" 666V821",blue,5)+dot(x,666+(j===0?p:1-p)*155,10,blue):"");
    }).join("")+(i===20?rect(105,788,1710,106,blue,20)+mid(960,857,"Plan     /     Schritte und betroffene Dateien",43,white):mid(960,840,"Jede Rolle erhält die für sie vorgesehenen Informationen.",40,steel,500));
 }
 if(i===25||i===29)return headline(i===25?"Wie prüft die Fabrik die Änderung?":"Die Tests sind bestanden. Und jetzt?",white)+
  flow(t,[["gate","Gate","Feste Regeln"],["view","Review","Qualität des Codes"]],i===25?0:1,true);
 if(i===28)return headline("Wenn das Gate einen Fehler meldet …",white)+flow(t,[["cross","Gate","Fehler melden"],["code","Builder","Nachbessern"],["gate","Gate","Erneut prüfen"]],Math.min(2,Math.floor(t/1.35)),true,.63)+label(960,905,"BEISPIEL   /   BEGRENZTE VERSUCHE",orange,26,"middle");
 if(i>=32&&i<=34)return logView(i,t);
 if(i===38||i===39)return seals(i,t);
 if(i===43)return headline("Nach der Übernahme")+flow(t,[["folder","Zielprojekt","Änderungen liegen vor"],["git","Git","Commit durch dich"]],1);
 if(i===44)return headline("Ein lokaler Prototyp")+flow(t,[["person","Einzelplatz","Vertrauter Rechner"],["code","Agenten","Lokale Prozesse"],["screen","Monitor","Lokale Oberfläche"]],-1)+mid(960,922,"Die Arbeitskopie ist keine Betriebssystem-Sandbox.",36,steel,500);
 if(i===45)return headline("Zum Ausprobieren")+flow(t,[ticket,["search","Recherche","Quellen prüfen"],["plan","Plan","Ohne Übernahme"]],2)+label(960,907,"research-only",teal,35,"middle");
 throw new Error("Unbekannte Szene "+i);
}
export function frame(i,t){
 const ch=cues[i].chapter, dark=[0,2,8,9,11,25,28,29,35,36,37,40,41,42,46].includes(i);
 const bg=rect(0,0,1920,1080,dark?ink:cream);
 const top=i===0||i===46?"":header(ch,dark);
 const foot=chapters.map((_,j)=>rect(100+j*289,1006,269,6,j<=ch?(dark?mint:blue):(dark?"#384a6b":line),3)).join("");
 return `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1920" height="1080">${bg+top+body(i,t)+foot}</svg>`;
}

// Condensed slides for presenting without the voice track.
export function overview(ch,title,rows,footnote){
 const dy=rows.length>4?94:153, first=rows.length>4?374:421;
 const list=rows.map(([name,role,note],j)=>{
  const y=first+j*dy;
  return icon(147,y-12,name,.58,blue)+text(228,y,role,41,ink,700)+text(644,y,note,38,steel)+rect(100,y+29,1720,2,line);
 }).join("");
 return `<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080">`+
  rect(0,0,1920,1080,cream)+header(ch,false)+headline(title)+list+text(100,961,footnote,33,teal,600)+
  chapters.map((_,j)=>rect(100+j*289,1006,269,6,j<=ch?blue:line,3)).join("")+"</svg>";
}
