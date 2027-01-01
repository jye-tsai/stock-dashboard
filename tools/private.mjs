// 看 / 改含個人金額的設定檔(chips/entry_plan.json、chips/rules.json)。repo 公開,落檔用 data.json 同一套混淆(防君子不防小人)。
// 看:node tools/private.mjs chips/entry_plan.json
// 改:先存成 repo 外的明文檔,改完 node tools/private.mjs chips/entry_plan.json /tmp/新檔.json
import fs from 'node:fs';
import { createRequire } from 'node:module';
const C = createRequire(import.meta.url)('../scripts/codec.js');
const [file, src] = process.argv.slice(2);
if (!file) { console.log('用法:node tools/private.mjs <設定檔> [新的明文檔]'); process.exit(1); }
if (src) fs.writeFileSync(file, C.stringify(await C.encode(JSON.parse(fs.readFileSync(src, 'utf8')))));
const { holdings, history, ...o } = await C.decode(JSON.parse(fs.readFileSync(file, 'utf8')));
console.log(JSON.stringify(o, null, 1));
