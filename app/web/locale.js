"use strict";
// Only application-owned text is passed to L. In particular, do not walk
// or translate the DOM after rendering. WebKit owns its marked text.
let language=window.micaLanguage||{choice:"system",active:"zh-Hans",words:{}};
const localeBindings=[];
const languageNames=[["zh-Hans","简体中文"],["en","English"],["ja","日本語"],["ko","한국어"]];
const languageTag=()=>({"zh-Hans":"zh-CN",en:"en-US",ja:"ja-JP",ko:"ko-KR"})[language.active];
function L(key,...values){
  const pattern=language.words[key]??key;
  return values.length?pattern.replace(/\{(\d+)\}/g,(_,n)=>String(values[n]??"")):pattern;
}
function localized(assign){localeBindings.push(assign);assign();}
function languageField(){
  return field("界面语言","同时更改侧栏、菜单和工作区。",opt("interfaceLanguage",language.choice,
    [["system","跟随系统"],...languageNames]));
}
function receiveLanguage(next){
  if(!languageNames.some(([id])=>id===next.active)||!next.words)return;
  language=next;
  document.documentElement.lang=languageTag();
  localeBindings.forEach(update=>update());
  windowInfo=null;
  sidebarThreads=[];
  recent();
  refreshPage();
  shell();
  if(route==="settings")$("interfaceLanguage")?.focus({preventScroll:true});
}
document.documentElement.lang=languageTag();
