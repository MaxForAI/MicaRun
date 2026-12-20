"use strict";
// Only application-owned text is passed to L. In particular, do not walk
// or translate the DOM after rendering. WebKit owns its marked text.
let language=window.micaLanguage||{choice:"system",active:"zh-Hans",words:{}};
const localeBindings=[];
const languageNames=[["zh-Hans","简体中文"],["en","English"],["ja","日本語"],["ko","한국어"]];
const languageTag=()=>({"zh-Hans":"zh-CN",en:"en-US",ja:"ja-JP",ko:"ko-KR"})[language.active];
function L(key,...values){
  const pattern=Object.hasOwn(language.words,key)?language.words[key]:key;
  return values.length?pattern.replace(/\{(\d+)\}/g,(_,n)=>String(values[n]??"")):pattern;
}
const wordSpace=()=>["en","ko"].includes(language.active)?" ":"";
const sentenceEnd=()=>wordSpace()?". ":"。";
function localized(assign){localeBindings.push(assign);assign();}
// The scheduler speaks the same protocol to the app and local API. Translate
// only its own labels, after logic such as memory-pressure checks has run.
// Bind whole phrases before individual clauses to allow per-language word order.
let statusPatterns=[];
localized(()=>{
  statusPatterns=Object.keys(language.words).filter(key=>key.includes("{0}")).map(key=>{
    const literal=s=>s.replace(/[.*+?^$()|[\]\\{}]/g,"\\$&");
    const parts=key.split(/\{\d+\}/).map(literal);
    return [key,new RegExp("^"+parts.join("(.+?)")+"$")];
  });
});
function statusText(source,depth=0){
  if(typeof source!=="string"||!source||language.active==="zh-Hans")return source||"";
  if(Object.hasOwn(language.words,source))return L(source);
  if(depth>=4||source.length>512||!/[\u3400-\u9fff]/.test(source))return source;
  for(const [key,pattern] of statusPatterns){
    const match=pattern.exec(source);
    if(match)return L(key,...match.slice(1).map(s=>statusText(s,depth+1)));
  }
  if(source.includes(" · "))return source.split(" · ").map(s=>statusText(s,depth+1)).join(" · ");
  return source;
}
function languageField(){
  return field(L("界面语言"),L("同时更改侧栏、菜单和工作区。"),opt("interfaceLanguage",language.choice,
    [["system",L("跟随系统")],...languageNames]));
}
function receiveLanguage(next){
  if(!languageNames.some(([id])=>id===next.active)||!next.words)return;
  language=next;
  if(ready&&!recommendLanguage)post("refreshProfile",{language:profileLanguage()});
  document.documentElement.lang=languageTag();
  localeBindings.forEach(update=>update());
  document.querySelector("main").setAttribute("aria-label",names[route]);
  windowInfo=null;
  sidebarThreads=[];
  recent();
  refreshPage();
  shell();
  if(route==="settings")$("interfaceLanguage")?.focus({preventScroll:true});
}
document.documentElement.lang=languageTag();
