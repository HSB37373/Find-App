// 푸시용 유사도 매칭 — 앱(index.html)의 AI-MATCH 블록을 그대로 불러 같은 기준으로 계산한다.
// 입력(stdin): {"fresh":[새 글...], "posts":[푸시를 켠 사람들의 진행 중 글...]}
// 출력(stdout): [{to, mine, mineTitle, mineType, target, targetTitle, score}]
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
const m = src.match(/\/\/ ==AI-MATCH-START==([\s\S]*?)\/\/ ==AI-MATCH-END==/);
const { aimScore } = new Function(m[1] + ';return {aimScore};')();
let input = '';
process.stdin.on('data', d => input += d);
process.stdin.on('end', () => {
  const { fresh = [], posts = [] } = JSON.parse(input || '{}');
  const out = [];
  for (const p of fresh) {
    for (const mine of posts) {
      if (mine.type === p.type || mine.status !== 'active' || mine.author_id === p.author_id || mine.id === p.id) continue;
      const r = aimScore(mine, p);
      if (r.ok) out.push({ to: mine.author_id, mine: mine.id, mineTitle: mine.title, mineType: mine.type,
                           target: p.id, targetTitle: p.title, score: r.total });
    }
  }
  process.stdout.write(JSON.stringify(out));
});
