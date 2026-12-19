"use strict";
const glyphs = {
 generate:'M3 9h18v10a2 2 0 01-2 2H5a2 2 0 01-2-2V9z M3 9l-1-4 18-3 1 4-18 3M7 4l4 3M14 3l4 3M10 12l5 3-5 3z',
 video:'M5 4h14a2 2 0 012 2v12a2 2 0 01-2 2H5a2 2 0 01-2-2V6a2 2 0 012-2z M10 9l5 3-5 3z M7 4v16 M17 4v16 M3 9h4M3 15h4M17 9h4M17 15h4',
 chat:'M7 4h10a4 4 0 014 4v7a4 4 0 01-4 4H9l-6 3V8a4 4 0 014-4z M8 10h8M8 14h5',
 mic:'M9 5a3 3 0 016 0v7a3 3 0 01-6 0z M5 10v2a7 7 0 0014 0v-2 M12 19v3',
 asr:'M8 3H5a2 2 0 00-2 2v3M16 3h3a2 2 0 012 2v3M8 21H5a2 2 0 01-2-2v-3 M21 16v3a2 2 0 01-2 2h-3M6 11v2M10 7v10M14 9v6M18 11v2',
 tts:'M3 10v4M7.5 5v14M12 8v8M16.5 3v18M21 9v6',
 volume:'M11 4 6 9H3v6h3l5 5z M15 9a4 4 0 010 6M18 6a8 8 0 010 12',
 models:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
 queue:'M4 18h2M4 12h2M4 6h2M10 6h10M10 12h10M10 18h10',
 api:'M8 6l-6 6 6 6M16 6l6 6-6 6M14 3l-4 18',
 plus:'M5 12h14M12 5v14', right:'M9 5l7 7-7 7', down:'M5 9l7 7 7-7',
 send:'M12 20V4M5 11l7-7 7 7', x:'M6 6l12 12M6 18L18 6',play:'M7 4l13 8-13 8z',stop:'M6 6h12v12H6z',
 pause:'M9 6v12M15 6v12M22 12a10 10 0 11-20 0 10 10 0 0120 0',
 check:'M5 12l5 5 10-10',minus:'M6 12h12',
 copy:'M10 9h9a2 2 0 012 2v9a2 2 0 01-2 2h-9a2 2 0 01-2-2v-9a2 2 0 012-2zM15 5V4a2 2 0 00-2-2H5a2 2 0 00-2 2v9a2 2 0 002 2',
 chip:'M7 5h10a2 2 0 012 2v10a2 2 0 01-2 2H7a2 2 0 01-2-2V7a2 2 0 012-2z M9 9h6v6H9z M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3',
 settings:'M9 3l1-1h4l1 3 2 1 3-.5 2 4L20 12l2 2.5-2 4-3-.5-2 1-1 3h-4l-1-3-2-1-3 .5-2-4L4 12l-2-2.5 2-4L7 6l2-1z M16 12a4 4 0 11-8 0 4 4 0 018 0',
 translate:'M3 5h12M9 2v3M5 8c2 5 5 7 8 8M13 5C12 10 8 15 3 17M13 21l4-11 4 11M14 18h6',
 note:'M6 3h8l5 5v11a2 2 0 01-2 2H6a2 2 0 01-2-2V5a2 2 0 012-2z M13 3v6h6M8 13h7M8 17h4',
 pen:'M16 4l4 4M4 20l1-5L17 3q1-1 2 0l2 2q1 1 0 2L9 19z',
 lock:'M7 10V7a5 5 0 0110 0v3M6 10h12a2 2 0 012 2v7a2 2 0 01-2 2H6a2 2 0 01-2-2v-7a2 2 0 012-2z M12 14v3',
 download:'M12 3v12M6 10l6 6 6-6M4 16v3a2 2 0 002 2h12a2 2 0 002-2v-3',
 folder:'M3 6a2 2 0 012-2h5l2 3h7a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z',
 wave:'M2 12h5l3-8 4 16 3-8h5',clock:'M22 12a10 10 0 11-20 0 10 10 0 0120 0M12 6v6l4 2',
 lightning:'M14 2L4 14h7l-1 8 10-12h-7z',
 refresh:'M4 10a8 8 0 0114-4l2 3M20 3v6h-6M20 14a8 8 0 01-14 4l-2-3M4 21v-6h6',
 info:'M22 12a10 10 0 11-20 0 10 10 0 0120 0M12 11v6M12 7v.5',
};
function icon(name, size=18) {
  return '<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+(glyphs[name]||glyphs.info)+'"/></svg>';
}
function waveArt() {
  const curves=[];
  // Two crossing ribbons, drawn at CSS resolution by WebKit.
  for(let j=0;j<2;j++) for(let k=0;k<37;k++){
    const t=k/36;
    const y=77+t*3;
    const path=j ?
      `M 5 81 C 103 82 110 ${126-72*t} 174 ${104-58*t} S 259 ${-2+126*t} 327 ${44+58*t} S 408 81 475 81` :
      `M 5 ${y} C 87 78 130 ${-41+148*t} 198 ${47+60*t} S 313 ${156-133*t} 365 ${95-41*t} S 433 78 475 78`;
    curves.push(`<path d="${path}" stroke="url(#silk${j})" stroke-width="1.35" opacity="${.46+.5*Math.abs(t-.5)}"/>`);
  }
  return `<svg viewBox="0 0 480 146" class="silk" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="silk0"><stop stop-color="#7166ff" stop-opacity="0"/><stop offset=".24" stop-color="#5942f6"/><stop offset=".5" stop-color="#9074fb"/><stop offset=".68" stop-color="#628efa"/><stop offset="1" stop-color="#5ed7e5" stop-opacity="0"/></linearGradient>
      <linearGradient id="silk1"><stop stop-color="#8c52f8" stop-opacity="0"/><stop offset=".31" stop-color="#ae73fa"/><stop offset=".56" stop-color="#9f81f7"/><stop offset=".76" stop-color="#43bad6"/><stop offset="1" stop-color="#35b3de" stop-opacity="0"/></linearGradient>
    </defs>${curves.join('')}</svg>`;
}
