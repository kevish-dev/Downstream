import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source = readFileSync(new URL("../downstream/static/app.js", import.meta.url), "utf8");
const html = readFileSync(new URL("../downstream/static/index.html", import.meta.url), "utf8");

// Exercise the controller offline, using only the controls declared by the page.
function controller(local=false){
  const elements = new Map();
  for(const [,id] of html.matchAll(/ id="([^"]+)"/g)){
    elements.set("#"+id,{
      style:{},hidden:false,value:"",setAttribute(){},scrollIntoView(){},
      replaceChildren(...options){this.options=options;this.length=options.length;this.value=options[0]?.value||"";}
    });
  }
  const native = {paused:true, currentTime:0,
    play(){this.paused=false;this.onplay();return Promise.resolve();},
    pause(){this.paused=true;this.onpause();}
  };
  elements.set(".screen",{replaceChildren(){}});
  elements.set("#playback video",{});
  const $ = key=>elements.get(key);
  $("#output").value=html.match(/<option value="([^"]+)" selected>/)[1];
  let preview, paused=false, tick, body;
  const window = {YT:{
    PlayerState:{PLAYING:1, PAUSED:2, ENDED:0},
    Player:class {
      constructor(id,options){this.events=options.events;this.events.onReady();}
      pauseVideo(){paused=true;}
      getPlayerState(){return 2;}
      loadVideoById(options){preview=options;paused=false;this.events.onStateChange({data:1});}
      getCurrentTime(){return 20;}
      destroy(){}
    }
  }};
  const context = vm.createContext({
    window,YT:window.YT,location:{hash:"",origin:"http://localhost"},
    document:{createElement:()=>native,querySelector:$,querySelectorAll:()=>[],addEventListener(){}},
    Option:class {constructor(text,value){this.text=text;this.value=value;}},
    setTimeout(){},clearTimeout(){},setInterval(fn){tick=fn;},clearInterval(){},
    async fetch(path,options){
      if(options.body && path==="/api/downloads") body=JSON.parse(options.body);
      const data=path==="/api/inspect" ? {
        local_preview:local,inspection_id:"inspection",video_id:"test",duration:90,best_video_id:"video",best_audio_id:"audio",
        formats:[{kind:"video",id:"video",height:720},{kind:"audio",id:"audio",ext:"m4a"},
          {kind:"video",id:"lower",height:360,fps:30},{kind:"video",id:"duplicate",height:360,fps:30},
          {kind:"video",id:"fast",height:360,fps:60}]
      } : {jobs:[],id:"job"};
      return {ok:true,json:()=>data};
    }
  });
  vm.runInContext(source,context);
  return {$,context,native,get preview(){return preview;},get body(){return body;},get paused(){return paused;},tick:()=>tick()};
}
const event={preventDefault(){}};
test("fractional times and hours round-trip",()=>{
  const {context}=controller();
  for(const value of [0,100,12450,59999,3600000,12345678]){
    assert.equal(vm.runInContext("parseTime(stamp("+value+"))",context),value);
  }
  for(const text of ["-2","00:60","0:99:01","","1.0001","abc"]){
    assert.ok(Number.isNaN(context.parseTime(text)));
  }
});
test("preview and export use the same selection, reset restores full download",async()=>{
  const c=controller(), {$}=c;
  await $("#inspect").onsubmit(event);
  assert.match($("#quality").options[0].text,/Original · 720p/);
  $("#from").value="00:12.5";
  $("#to").value="20";
  $("#from").onchange();
  assert.equal($("#download").textContent,"Download");
  $("#preview").onclick();
  assert.equal(c.preview.startSeconds,12.5);
  assert.equal(c.preview.endSeconds,20);
  c.tick();
  assert.equal(c.paused,true);
  $("#rights").checked=true;
  await $("#export").onsubmit(event);
  assert.deepEqual(Object.keys(c.body).sort(),["end_ms","inspection_id","output","rights_confirmed","start_ms"]);
  assert.equal(c.body.output,"mp4");
  assert.equal(c.body.start_ms,12500);
  assert.equal(c.body.end_ms,20000);
  $("#reset").onclick();
  $("#rights").checked=true;
  await $("#export").onsubmit(event);
  assert.ok(!("start_ms" in c.body));
  assert.ok(!("end_ms" in c.body));
  assert.equal(c.body.output,"mp4");
});
test("invalid bounds block preparation and preview",async()=>{
  const {$}=controller();
  await $("#inspect").onsubmit(event);
  $("#from").value="01:30";
  $("#from").onchange();
  assert.equal($("#download").disabled,true);
  assert.equal($("#preview").disabled,true);
  $("#reset").onclick();
  assert.equal($("#download").disabled,false);
});

test("native preview plays the chosen interval and stops at its end",async()=>{
  const c=controller(true), {$,native}=c;
  await $("#inspect").onsubmit(event);
  assert.equal(native.src,"/api/preview/inspection?start=0&end=500");
  $("#from").value="12.345";
  $("#to").value="34.5";
  $("#from").onchange();
  $("#preview").onclick();
  assert.equal(native.src,"/api/preview/inspection?start=12345&end=34500");
  assert.equal(native.paused,false);
  native.currentTime=22.155;
  c.tick();
  assert.equal(native.paused,true);
});
test("successful local downloads show their destination without a second save",()=>{
  const {context}=controller();
  const markup=context.jobMarkup({id:"job",title:"Movie",artifacts:[],status:"completed",local:true,
    saved_name:"Movie (1).mkv",selection:{output:"original"},format:{height:1080}});
  assert.match(markup,/Saved to Downloads\/Movie \(1\).mkv/);
  assert.match(markup,/1080p · MKV/);
  assert.doesNotMatch(markup,/Save file/);
});

test("quality options deduplicate codecs, preserve fps and apply to clips and full downloads",async()=>{
  const c=controller(), {$}=c;
  await $("#inspect").onsubmit(event);
  const select=$("#quality");
  assert.deepEqual(select.options.map(o=>o.text),["Original · 720p","360p · 60 fps","360p · 30 fps"]);
  select.value="lower";
  $("#output").value="mkv";
  select.onchange();
  $("#to").value="25";
  $("#to").onchange();
  $("#rights").checked=true;
  await $("#export").onsubmit(event);
  assert.equal(c.body.format_id,"lower");
  assert.equal(c.body.end_ms,25000);
  assert.equal(c.body.output,"mkv");
  $("#reset").onclick();
  $("#rights").checked=true;
  await $("#export").onsubmit(event);
  assert.equal(c.body.format_id,"lower");
  assert.equal(c.body.output,"mkv");
  assert.ok(!("end_ms" in c.body));
  await $("#inspect").onsubmit(event);
  assert.equal(select.value,"");
});

test("failed local clips offer an explicit disk trim without changing other downloads",()=>{
  const {context}=controller();
  const job={id:"job",title:"Movie",artifacts:[],status:"failed",local:true,
    message:"Media server returned HTTP 403.",format:{height:2160,fps:60},
    selection:{mode:"video",output:"original",start_ms:56969,end_ms:127000}};
  const markup=context.jobMarkup(job);
  assert.match(markup,/Trim locally/);
  assert.match(markup,/00:56.969 – 02:07/);
  assert.match(markup,/Retry/);
  const mp4=context.jobMarkup({...job,selection:{...job.selection,output:"mp4"}});
  assert.match(mp4,/2160p · 60 fps · MP4/);
  assert.match(mp4,/Trim locally/);
  assert.doesNotMatch(context.jobMarkup({...job,local:false}),/Trim locally/);
  assert.doesNotMatch(context.jobMarkup({...job,selection:{mode:"video",output:"original"}}),/Trim locally/);
});
