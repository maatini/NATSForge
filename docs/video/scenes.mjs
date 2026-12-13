import {at,duration} from "./timeline.mjs";
// SVG-Bühne in Full HD. Alle Zeitangaben in Sekunden.
const ice = "#81edff", gold = "#ffc363", white = "#f3f9ff", dim = "#a3bdcd";
const black = "#071422", green = "#81f3bd", edge = "#2a465d", panel = "#102436";
const clamp = x => Math.min(1, Math.max(0, x));
const ease = x => 1 - (1-clamp(x))**3;
const seq = (n, fn) => Array.from({length:n}, (_,i)=>fn(i)).join("");
const group = (s, tr="", a=1) => a<=0 ? "" : `<g transform="${tr}" opacity="${clamp(a)}">${s}</g>`;
const enter = (s,t,d=0) => group(s,`translate(0 ${44*(1-ease((t-d)/.72))})`,(t-d)/.4);
const box = (x,y,w,h,r,c,b="none",sw=2) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${c}" stroke="${b}" stroke-width="${sw}"/>`;
const dot = (x,y,r,c) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
const path = (d,c,w=2,f="none") =>
  `<path d="${d}" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" fill="${f}"/>`;
const txt = (x,y,s,size,c=white,weight=500,anchor="start",mono=false,spacing=0) =>
  `<text x="${x}" y="${y}" font-family="${mono?"Menlo,monospace":"Helvetica Neue,sans-serif"}" letter-spacing="${spacing}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}" fill="${c}">${s}</text>`;
const label = (x,y,s,c=ice,align="start") => txt(x,y,s,25,c,600,align,true,2);
const mid = (x,y,s,size,c=white,b=600) => txt(x,y,s,size,c,b,"middle");
const check = (x,y,c=green) => path(`M${x-12} ${y}l8 9 18 -20`,c,5);
const mark = (x,y,k) => group(
  path("M0 -35L30 -17V17L0 35 -30 17V-17Z",ice,4)+
  path("M-16 10V-9L0 -19 16 -9V10L0 19",gold,4)+dot(0,0,5,white),
  `translate(${x} ${y}) scale(${k})`);
const name = (x,y,size,align="start") => txt(x,y,`NATS<tspan fill="${gold}">Forge</tspan>`,size,ice,700,align,false,-.035*size);
const defs = `<defs>
<radialGradient id="bg" cx="70%" cy="40%" r="80%"><stop stop-color="#10304a"/><stop offset="1" stop-color="#040c17"/></radialGradient>
<radialGradient id="light"><stop stop-color="#3fdcff" stop-opacity=".32"/><stop offset="1" stop-color="#1b9cc2" stop-opacity="0"/></radialGradient>
<linearGradient id="wire"><stop stop-color="#ffab51"/><stop offset=".52" stop-color="#94f0ff"/><stop offset="1" stop-color="#32bfe5"/></linearGradient>
<pattern id="grid" width="48" height="48" patternUnits="userSpaceOnUse"><circle cx="24" cy="24" r="1.5" fill="#46627b" opacity=".38"/></pattern>
</defs>`;
function current(t,base) {
  function height(x,i) {
    return base+Math.sin(x*.006+t*.7+i*.16)*72 + Math.sin(x*.009-t*.8+i*.23)*23 + i*4;
  }
  const waves = seq(19,i=>path("M"+seq(66,j=>{
    const x=j*30;
    return x+" "+height(x,i).toFixed(1)+" ";
  }),"url(#wire)",i%6 ? 1:2.4));
  return group(waves,"",.26)+seq(130,i=>{
    const x=(i*127+t*(34+i%7*8))%1980-30;
    const y=height(x,i%19)+(i%3===0?105*Math.sin(i*12.23):0);
    return dot(x,y,1+i%4*.53,x<750?gold:ice);
  });
}
function dial(x,y,r,time,title,foot,t,a,p) {
  const scale = r/300;
  const phase = p*2*Math.PI;
  const u = 282*Math.sin(phase), v = -282*Math.cos(phase);
  return group(dot(0,0,430,"url(#light)")+dot(0,0,305,black)+
    seq(120,i=> group(path(`M0 -322V-${i%5?332:346}`,i%5?edge:a,i%5?2:4),`rotate(${i*3})`))+
    `<circle r="282" fill="none" stroke="${edge}" stroke-width="9"/>
    <circle r="282" fill="none" stroke="${a}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${1771.86*p} 1800" transform="rotate(-90)"/>`+
    dot(u,v,38,"url(#light)")+dot(u,v,11,white)+
    label(0,-123,title,a,"middle")+txt(0,42,time,142,white,700,"middle",true,-8)+mid(0,136,foot,35,dim,500),
    `translate(${x} ${y}) scale(${scale*(1+.012*Math.sin(1.7*t))})`);
}
const coral="#ff9e84";
function intro(t) {
  return current(t,792)+
    mark(164,270,.97)+label(226,280,"FALLBEISPIEL   /   POMODORO",dim)+
    enter(name(120,484,157),t+.25)+
    enter(txt(130,603,"Die vierte Pause",78,white,600),t,.42)+
    enter(txt(134,685,"Vom Ticket zur geprüften Änderung",42,dim),t,.86)+
    dial(1430,504,298,"04:"+String(59-Math.floor(t)),"PAUSE","Nach Runde 4",t,gold,(1-(1+t)/300)*ease(t/1.1));
}
function header(i,title) {
  return mark(134,105,.7)+name(176,120,44)+label(1800,115,"0"+i+"  /  "+title,dim,"end")+
    path("M120 166H1800",edge);
}
function rule(t) {
  const x=i=>320+425*i;
  const u=t-at("rule");
  const actual=t-at("actual");
  return header(1,"TICKET  /  PAUSENDAUER")+
    txt(120,321,"Drei kurze Pausen, dann eine lange",78,white,700)+
    seq(4,i=>enter(
      label(x(i),479,"RUNDE "+(i+1),i===3?gold:dim,"middle")+
      mid(x(i),640,i===3?"15:00":"05:00",108,i===3?gold:white)+
      box(x(i)-166,701,332,9,4,edge)+
      box(x(i)-166,701,(i===3?332:111)*ease((u-.24*i)/1.3),9,4,i===3?gold:ice),u,.22*i))+
    enter(mid(x(3),808,"Ergebnis   05:00",44,coral),actual);
}
function spec(t) {
  const u=t-at("test"), showing=t-at("seconds"), locked=t-at("locked");
  const value=t-at("value");
  const line=(y,code)=>txt(191,y,'<tspan fill="#81edff">assert</tspan> '+code,46,white,500,"start",true);
  return header(2,"TESTER  /  VORGABE")+
    txt(120,304,"Die Regel als Test",83,white,700)+
    enter(box(120,378,1680,338,24,black,edge)+label(190,459,"tests/test_timer.py",dim)+
      line(560,'timer.phase == <tspan fill="#ffc363">"long_break"</tspan>'),u,.32)+
    enter(line(647,'timer.remaining_at(now) == <tspan fill="#ffc363">900</tspan>'),showing)+
    group(box(900,245,872,83,18,panel,edge)+mid(1336,300,"Sollwert   ·   900 Sekunden",39,gold), "", ease((value+.8)/.55))+
    enter(path("M162 805v-15a18 18 0 0 1 36 0v15",ice,5)+box(154,804,52,40,7,ice)+
      txt(237,840,"Der Builder darf die Testdatei nicht ändern.",45,ice,600),locked);
}
function execution(t) {
  const fix=t>=at("repair"), rerun=t>=at("gate");
  const active=fix&&!rerun?1:rerun?2:0;
  const c=[coral,gold,green][active];
  const elapsed=t-at(["failure","repair","gate"][active]);
  const result=rerun?elapsed>2.65:true;
  const status=rerun?(result?"900 s":"…"):"300 s";
  const progress=active===0?0:active-1+ease(elapsed/.68);
  return header(3,"BEISPIEL  /  FEHLERKORREKTUR")+
    path("M360 307H1560",edge,5)+path("M360 307H"+(360+progress*600),ice,5)+
    ["Gate","Builder","Gate"].map((stage,i)=>{
      const x=360+600*i;
      const color=i===active?c:i<active?ice:dim;
      return dot(x,307,23,black)+dot(x,307,i===active?18:10,color)+
        mid(x,396,stage,44,color);
    }).join("")+
    (active===1?
      enter(mid(960,542,"Die Sonderregel für Runde vier",65,white)+
        box(127,624,1666,141,18,black,edge)+
        txt(960,710,'self.phase = "long_break" <tspan fill="#ffc363">if self.round == 4</tspan> else "short_break"',39,ice,500,"middle",true),elapsed)
      :enter(mid(960,546,rerun?"Derselbe Test nach der Korrektur":"Der erste Versuch schlägt fehl",66,white)+
        box(233,630,1454,152,24,black,edge)+
        mid(590,725,"Erwartet   900 s",54,dim)+path("M941 664V746",edge)+
        mid(1288,725,"Ergebnis   "+status,54,result?c:dim)+
        (rerun&&result?check(1590,706):""),elapsed));
}
function verdict(t) {
  const u=t-at("review"), changed=t-at("changes");
  const hypothetical=changed>=0;
  return header(4,"REVIEW  /  FREIGABE")+
    txt(120,327,"Nur der geprüfte Stand ist freigegeben",78,white,700)+
    seq(3,i=>{
      const x=120+577*i;
      const invalid=i===2&&hypothetical;
      const c=invalid?coral:green;
      return enter(box(x,455,504,233,22,black,edge)+
        label(x+48,536,["GATE","REVIEWER","APPLY"][i],dim)+
        txt(x+48,624,invalid?"Stand B":"Stand A",55,c,600)+
        (invalid?path("M"+(x+413)+" 590l32 32m-32 0l32 -32",coral,6):check(x+430,608)),u,i*1.15);
    })+
    (hypothetical?enter(mid(960,813,"Beispiel   ·   Datei nachträglich geändert   →   Übernahme gestoppt",42,coral),changed):
      enter(mid(960,813,"Tests und Review beziehen sich auf dieselben Dateien und Inhalte.",42,dim,500),u,1.3));
}
function apply(t) {
  const u=t-at("apply"), confirm=t-at("confirm");
  return header(5,"MONITOR  /  BEISPIEL")+
    txt(120,310,"Stand A übernehmen",78,white,700)+
    enter(box(120,379,1680,459,22,panel,edge)+
      check(198,460)+txt(239,475,"Gate passed",40,green,600)+
      check(628,460)+txt(669,475,"Review passed",40,green,600)+
      path("M176 522H1744",edge)+label(180,584,"CHANGES  /  AUSZUG",dim)+
      seq(2,i=>enter(txt(180,673+78*i,["pomodoro/timer.py","tests/test_timer.py"][i],40,white,500,"start",true),u,.28+i*.25)),u)+
    enter(box(1090,586,270,94,15,confirm<0?ice:black,ice)+mid(1225,647,"Dry run",37,confirm<0?black:ice)+
      path("M1392 633h67m-14 -14l14 14 -14 14",dim,4)+
      box(1494,586,238,94,15,confirm<0?black:gold,gold)+mid(1613,647,"Apply",37,confirm<0?gold:black)+
      mid(1410,758,confirm<0?"Vorschau":"Übernahme ohne Commit",36,white,500),u,.66);
}
export function frame(t) {
  const cuts=[0,...["rule","test","failure","review","apply"].map(at)];
  const idx=cuts.filter(v=>t>=v).length-1;
  const content=[intro,rule,spec,execution,verdict,apply][idx](t);
  const opacity=Math.min(idx===0?1:ease((t-cuts[idx])/.32),clamp(((cuts[idx+1]??duration)-t)/(idx===5?.58:.15)));
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080">${defs}${box(0,0,1920,1080,0,"url(#bg)")}${box(0,0,1920,1080,0,"url(#grid)")}${group(content,"",opacity)}${box(0,1073,1920*t/duration,7,0,"url(#wire)")}</svg>`;
}
