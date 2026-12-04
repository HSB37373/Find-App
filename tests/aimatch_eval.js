#!/usr/bin/env node
// 유사도 매칭 평가 — index.html 의 AI-MATCH 블록을 원석(wonseok-dev) 브랜치의 테스트셋 50건으로 돌린다.
//   node tests/aimatch_eval.js [-v]
// 테스트셋은 저장소에 복사하지 않고 git 에서 바로 읽는다(origin/wonseok-dev:testdata/*). 네트워크 불필요(fetch 는 미리).
// A=정답 있음(같은 물건) 10건, B=비슷하지만 다른 물건 10건, C=대응 없음 15건. 목표: A top1 10/10, B·C 오추천 0.
const fs=require('fs'),path=require('path'),cp=require('child_process');
const ROOT=path.join(__dirname,'..');
const git=(f)=>cp.execFileSync('git',['show','origin/wonseok-dev:'+f],{cwd:ROOT,encoding:'utf8'});
const src=fs.readFileSync(path.join(ROOT,'index.html'),'utf8');
const m=src.match(/\/\/ ==AI-MATCH-START==([\s\S]*?)\/\/ ==AI-MATCH-END==/);
if(!m){console.error('index.html 에 AI-MATCH 블록이 없음');process.exit(2);}
const api=new Function(m[1]+';return {aimScore,aimRank,aimRankFull,aimAnalyze};')();
const posts=JSON.parse(git('testdata/posts.json')),truth=JSON.parse(git('testdata/ground_truth.json'));
const root={};new Function('root',git('testdata/match_eval.js').replace(/\}\)\((typeof .*?)\);\s*$/,'})(root);'))(root);
const ev=root.MatchEval||root.matchEval||Object.values(root)[0];
// 원석 데이터(place)를 우리 앱 글 모양(coords/location/status)으로
const P=(Array.isArray(posts)?posts:posts.posts).map((p,i)=>Object.assign({},p,{id:i+1,status:'active',likes:[],
  coords:p.place?{lat:p.place.lat,lng:p.place.lng,addr:p.place.addr,detail:p.place.detail}:null,
  location:p.place?(p.place.detail?p.place.addr+' '+p.place.detail:p.place.addr):''}));
const r=ev.evaluate?ev.evaluate(api,P,truth):ev(api,P,truth),M=r.metrics,verbose=process.argv.includes('-v');
console.log(`A(정답 ${M.groups.A.n}): top1 ${M.groups.A.top1}  in3 ${M.groups.A.in3}  A에 섞인 오추천 ${M.groups.A.wrongItems}`);
console.log(`B(다른 물건 ${M.groups.B.n}): 추천해버림 ${M.groups.B.withRec} (항목 ${M.groups.B.wrongItems})`);
console.log(`C(대응 없음 ${M.groups.C?M.groups.C.n:0}): 추천해버림 ${M.groups.C?M.groups.C.withRec:0}`);
let bad=M.groups.A.top1<M.groups.A.n||M.groups.B.withRec>0||(M.groups.C&&M.groups.C.withRec>0);
for(const q of P.filter(p=>p.type==='lost')){
  const t=truth.lost[q.key],rk=api.aimRankFull(q,P,'x'),wrong=rk.top.filter(x=>!(t.expected||[]).includes(x.post.key));
  if(wrong.length||verbose){
    console.log(`\n[${t.group}] ${q.key} ${q.title} | ${q.desc.slice(0,50)}`);
    rk.top.forEach(x=>console.log(`  ${(t.expected||[]).includes(x.post.key)?'OK ':'BAD'} ${x.post.key} ${x.r.total} | ${x.post.title} | ${x.r.why.join(' / ')} || ${x.r.warn.join(' / ')}`));
    rk.excluded.forEach(x=>console.log(`  excl ${x.post.key} ${x.r.total} ${x.r.exclMsg}`));
  }
}
let rev=0,revN=0;   // 역방향: 습득물 기준으로 분실물 찾기
for(const [lk,t] of Object.entries(truth.lost))for(const fk of (t.expected||[])){
  const rk=api.aimRankFull(P.find(p=>p.key===fk),P,'x');revN++;
  if(rk.top[0]&&rk.top[0].post.key===lk)rev++;else{bad=true;console.log('REV MISS',fk,'->',rk.top.map(x=>x.post.key+':'+x.r.total).join(','));}
}
console.log(`역방향(습득→분실) top1 ${rev}/${revN}`);
process.exit(bad?1:0);
