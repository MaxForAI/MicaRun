"use strict";
// A Foundation dictionary can reach WebKit in a different key order on every
// call. Arrays (including the list of available precisions) are ordered.
function sameData(a,b){
  if(a===b)return true;
  if(!a||!b||typeof a!=="object"||typeof b!=="object")return false;
  if(Array.isArray(a))return Array.isArray(b)&&a.length===b.length&&a.every((item,i)=>sameData(item,b[i]));
  if(Array.isArray(b))return false;
  const keys=Object.keys(a);
  return keys.length===Object.keys(b).length&&keys.every(k=>Object.hasOwn(b,k)&&sameData(a[k],b[k]));
}

// Keep the browser in charge of marked text. Some versions of WebKit deliver
// the Return that accepted a candidate immediately after compositionend.
let composing=null, justCommitted=null;
const inIME=e=>e.isComposing||e.keyCode===229||e.target===composing;
function submitKey(e){
  if(e.key!=="Enter"||e.shiftKey||inIME(e))return false;
  e.preventDefault();
  return !e.repeat&&e.target!==justCommitted;
}
document.addEventListener("compositionstart",e=>{
  composing=e.target;
  justCommitted=null;
},true);
document.addEventListener("compositionend",e=>{
  if(composing===e.target)composing=null;
  justCommitted=e.target;
  setTimeout(()=>{if(justCommitted===e.target)justCommitted=null;},0);
  scheduleRefresh();
},true);
document.addEventListener("keyup",()=>{justCommitted=null;},true);

// A real registry change may still arrive while a native menu is tracking.
// Only defer the structural repaint. Task events, stats and audio stay live.
// On older WebKit without :open, hold it until selection, blur or dismissal.
const canSeeMenu=CSS.supports("selector(select:open)");
let pagePending=false, scenePending=false, repaintTimer=0, legacyMenu=null;
const pendingSpeech=[];
// A transcript may arrive several seconds after recording ends. Never
// steal focus from a marked word, a tracking popup, or a confirmation.
function deferSpeech(apply){
  if(!composing?.isConnected&&!menuOpen()&&!document.getElementById("dialog").open)return false;
  pendingSpeech.push(apply);
  scheduleRefresh();
  return true;
}
document.getElementById("dialog").addEventListener("close",()=>scheduleRefresh());
function clearRefresh(){
  clearTimeout(repaintTimer);
  repaintTimer=0;pagePending=false;legacyMenu=null;
  if(scenePending||pendingSpeech.length)scheduleRefresh();
}
function scheduleRefresh(delay=0){
  if((pagePending||scenePending||pendingSpeech.length)&&!repaintTimer)repaintTimer=setTimeout(()=>{
    repaintTimer=0;
    if(composing?.isConnected)return;
    if(menuOpen()){
      if(canSeeMenu)scheduleRefresh(100);
      return;
    }
    if(scenePending){scenePending=false;refreshOpenScene();}
    if(pagePending)refreshPage();
    if(pendingSpeech.length&&!$("dialog").open){
      pendingSpeech.shift()();
      if(pendingSpeech.length)scheduleRefresh();
    }
  },delay);
}
function menuOpen(){
  return canSeeMenu?!!document.querySelector("select:open"):!!legacyMenu?.isConnected;
}
if(!canSeeMenu){
  for(const type of ["pointerdown","keydown"])document.addEventListener(type,e=>{
    legacyMenu=e.target instanceof HTMLSelectElement && !["Escape","Tab"].includes(e.key)?e.target:null;
    if(!legacyMenu)scheduleRefresh();
  },true);
  document.addEventListener("change",e=>{
    if(e.target===legacyMenu){legacyMenu=null;scheduleRefresh();}
  },true);
}
document.addEventListener("blur",e=>{
  if(e.target===legacyMenu)legacyMenu=null;
  if(e.target===composing)composing=null;
  scheduleRefresh();
},true);
function refreshPage(){
  if(composing?.isConnected||menuOpen()){
    pagePending=true;
    if(!composing?.isConnected&&canSeeMenu)scheduleRefresh(100);
    return;
  }
  clearRefresh();
  if(route==="chat"){
    syncChatModels();
    renderProfile();
    return;
  }
  const el=document.activeElement;
  const restore=el.id&&$("page").contains(el)&&el.matches("input,textarea,select");
  const caret=restore&&el.selectionStart!=null?[el.selectionStart,el.selectionEnd,el.selectionDirection]:null;
  const top=el.scrollTop,scroll=$("page").querySelector(".scroll")?.scrollTop;
  views[route]();
  if(restore&&!el.isConnected&&$(el.id)){
    const next=$(el.id);
    next.focus({preventScroll:true});
    if(caret)next.setSelectionRange(...caret);
    next.scrollTop=top;
  }
  const scroller=$("page").querySelector(".scroll");
  if(scroll&&scroller)scroller.scrollTop=scroll;
}
function setDisabled(el,value){
  if(el.disabled!==!!value)el.disabled=!!value;
}
// Keep required text fields editable, including marked text. A candidate
// confirmation must not also trigger the associated action.
const requiredTextFields=new WeakSet();
function bindRequiredText(input,action,commit=()=>{},blocked=()=>false){
  if(requiredTextFields.has(input))return;
  requiredTextFields.add(input);
  const root=input.closest("dialog")||$("page");
  const control=()=>root.querySelector(`[data-action="${action}"]`);
  const sync=e=>{
    const button=control(), editing=composing===input||e?.isComposing;
    if(e&&!editing)commit(input.value);
    if(button)setDisabled(button,!ready||blocked()||editing||!input.value.trim());
  };
  input.required=true;
  for(const event of ["input","compositionstart","compositionend"])input.addEventListener(event,sync);
  input.onkeydown=e=>{if(submitKey(e))control()?.click();};
  sync();
}
function setText(el,value){
  if(el.textContent!==value)el.textContent=value;
}
// Only use for self-contained, non-editable fragments.
const lastMarkup=new WeakMap();
function setMarkup(el,markup){
  if(lastMarkup.get(el)===markup)return;
  el.innerHTML=markup;
  lastMarkup.set(el,markup);
}
