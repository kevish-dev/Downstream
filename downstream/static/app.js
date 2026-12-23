"use strict";

const $ = (selector) => document.querySelector(selector);
const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

let accessToken = "";
const terminal = new Set(["completed","failed","cancelled","interrupted","expired"]);
function bytes(value){
  if(value === null || value === undefined || !Number.isFinite(Number(value))) return "Unknown";
  const n = Number(value); if(n < 1024) return `${n} B`;
  const units=["KB","MB","GB","TB"]; let v=n/1024, i=0;
  while(v>=1024 && i<units.length-1){v/=1024;i++;}
  return `${v.toFixed(v>=100 ? 0 : 1)} ${units[i]}`;
}
function notice(message){$("#notice").textContent=message || "";$("#notice").hidden=!message;}
let toastTimer;
function toast(message){clearTimeout(toastTimer);$("#toast").textContent=message;$("#toast").hidden=false;toastTimer=setTimeout(()=>$("#toast").hidden=true,6000);}
async function api(path, options={}){
  const response=await fetch(path,{credentials:"same-origin",...options, headers:{"Content-Type":"application/json",...(accessToken?{"Authorization":"Bearer "+accessToken}:{}),...options.headers}});
  if(response.status===401 && path!=="/api/session"){
    if(!$("#access-dialog").open) $("#access-dialog").showModal();
    throw new Error("Enter your server access key to connect.");
  }
  if(!response.ok){
    const data=await response.json().catch(()=>({detail:`Request failed (${response.status}).`}));
    const error = new Error(typeof data.detail === "string" ? data.detail : "Check your selection and try again.");
    error.status = response.status;
    throw error;
  }
  return response.status===204 ? null : response.json();
}

let info, duration, start, end, player, playerReady, apiReady, watchdog, ticker;
let submitting = false, jobs = [], previewing = false;
let seekTimer, nativeVideo, nativeOffset, stillFrame;
const current = new Set();
const isClip = () => start > 0 || end < duration;
const pad = n => String(n).padStart(2,"0");
function stamp(ms){
  const s = Math.floor(ms/1000), h = Math.floor(s/3600);
  const fraction = ms % 1000 ? "." + String(ms%1000).padStart(3,"0").replace(/0+$/,"") : "";
  return (h ? h+":" : "") + pad(Math.floor(s/60)%60)+":"+pad(s%60)+fraction;
}
function parseTime(text){
  const parts = text.trim().split(":");
  if(!/^(?:\d+:){0,2}\d+(?:\.\d{1,3})?$/.test(text.trim()) || parts.slice(1).some(v=>Number(v)>=60)) return NaN;
  return Math.round(parts.reduce((total,v)=>total*60+Number(v),0)*1000);
}
function message(selector,text=""){
  $(selector).textContent = text;
  $(selector).hidden = !text;
}
function loadPlayerAPI(){
  if(window.YT?.Player) return Promise.resolve();
  if(!apiReady) apiReady = new Promise((resolve,reject)=>{
    window.onYouTubeIframeAPIReady = resolve;
    const script = document.createElement("script");
    script.src = "https://www.youtube.com/iframe_api";
    script.onerror = reject;
    document.head.append(script);
  });
  return apiReady;
}
function pause(){
  previewing = false;
  clearTimeout(seekTimer);
  clearInterval(ticker);
  if(nativeVideo) nativeVideo.pause();
  else if(playerReady) player.pauseVideo();
  $("#preview").textContent = "Preview";
}
function clearEditor(){
  pause();
  clearTimeout(watchdog);
  player?.destroy();
  player = info = null;
  playerReady = false;
  releaseNative();
  $("#preview").disabled = true;
  $("#editor").hidden = true;
  $("#rights").checked = false;
  for(const id of ["#previewError","#exportError","#timeError"]) message(id);
}
function releaseNative(){
  if(!nativeVideo) return;
  nativeVideo.onerror = nativeVideo.onplay = nativeVideo.onpause = null;
  nativeVideo.removeAttribute("src");
  nativeVideo.load();
  nativeVideo.remove();
  nativeVideo = null;
}
function localRange(offset, limit, play){
  const video=nativeVideo;
  nativeOffset=offset;
  stillFrame=!play;
  video.src="/api/preview/"+info.inspection_id+"?start="+offset+"&end="+limit;
  if(play) video.play().catch(()=>{ /* native play control remains available */ });
}
function mountPlayer(source){
  if(!source.local_preview || !duration || accessToken) return mountEmbed(source);
  const video = document.createElement("video");
  nativeVideo = video;
  video.playsInline = video.controls = true;
  video.preload = "auto";
  video.onloadeddata=()=>{
    if(stillFrame && video===nativeVideo) video.currentTime=0.001;
  };
  $(".screen").replaceChildren(video);
  video.onerror = ()=>{
    if(source!==info || video!==nativeVideo) return;
    pause();
    releaseNative();
    playerReady=false;
    $("#preview").disabled=true;
    mountEmbed(source);
  };
  video.onplay = ()=>{
    if($("#downloads").hidden){pause();return;}
    if(stillFrame){
      clearTimeout(seekTimer);
      localRange(start,end,true);
      return;
    }
    $("#preview").textContent="Pause";
    clearInterval(ticker);
    ticker=setInterval(()=>{
      const ms=nativeOffset+Math.round(video.currentTime*1000);
      $("#cursor").style.left=Math.min(100,100*ms/duration)+"%";
      if(ms>=end) pause();
    },50);
  };
  video.onpause = ()=>{
    clearInterval(ticker);
    $("#preview").textContent="Preview";
  };
  playerReady=true;
  $("#preview").disabled=false;
  // Only fetch a short opening frame until the user asks for playback.
  localRange(0,Math.min(500,end),false);
}
async function mountEmbed(source){
  const failed = ()=>{
    if(source !== info) return;
    clearTimeout(watchdog);
    pause();
    playerReady = false;
    $("#preview").disabled = true;
    message("#previewError","Preview unavailable. Inspect the link again or enter start and end times.");
  };
  watchdog = setTimeout(failed,15000);
  try {
    await loadPlayerAPI();
    if(source !== info) return;
    $(".screen").innerHTML = '<div id="player"></div>';
    player = new YT.Player("player",{
      width:"100%",height:"100%",videoId:source.video_id,
      host:"https://www.youtube-nocookie.com",
      playerVars:{origin:location.origin,playsinline:1,rel:0},
      events:{
        onReady(){
          if(source !== info) return;
          clearTimeout(watchdog);
          message("#previewError");
          playerReady = true;
          $("#preview").disabled = !$("#timeError").hidden;
        },
        onError:failed,
        onStateChange({data}){
          if(source !== info || !playerReady) return;
          clearInterval(ticker);
          $("#preview").textContent = "Preview";
          if(data !== YT.PlayerState.PLAYING){
            if(data===YT.PlayerState.ENDED) previewing=false;
            return;
          }
          if($("#downloads").hidden){pause();return;}
          $("#preview").textContent = "Pause";
          ticker = setInterval(()=>{
            const position = Math.round(player.getCurrentTime()*1000);
            $("#cursor").style.left = Math.min(100,position/duration*100)+"%";
            if(previewing && position >= end) pause();
          },50);
        }
      }
    });
  } catch { apiReady = null; failed(); }
}
$("#preview").onclick = ()=>{
  if(!playerReady) return;
  if(nativeVideo){
    if(!nativeVideo.paused){pause();return;}
    clearTimeout(seekTimer);
    localRange(start,end,true);
    return;
  }
  if(player.getPlayerState() === 1){pause();return;}
  clearTimeout(seekTimer);
  previewing = true;
  player.loadVideoById({videoId:info.video_id, startSeconds:start/1000, endSeconds:end/1000});
};

function resolution(video){
  if(!video.height) return video.width ? video.width+"px wide" : "";
  return Math.min(video.width || video.height,video.height)+"p";
}
function qualityLabel(video){
  return [resolution(video),video.fps && Math.round(video.fps)+" fps",
    video.dynamic_range && video.dynamic_range!=="SDR" && video.dynamic_range
  ].filter(Boolean).join(" · ");
}
function populateQualities(){
  const select=$("#quality");
  const tracks=info.formats.filter(f=>f.kind==="video" && (f.has_audio || info.best_audio_id));
  // Equal resolution, frame rate and range share a single choice. The
  // inspection returns the extractor's preferred codec first.
  const best=tracks.find(f=>f.id===info.best_video_id);
  const labels=new Set(best ? [qualityLabel(best)] : []);
  const options=[new Option(best ? ["Original",qualityLabel(best)].filter(Boolean).join(" · ") :
    "No video with audio available","")];
  tracks.sort((a,b)=>(b.height||0)-(a.height||0) || (b.fps||0)-(a.fps||0));
  for(const video of tracks){
    const label=qualityLabel(video);
    if(!video.height || labels.has(label)) continue;
    labels.add(label);
    options.push(new Option(label,video.id));
  }
  select.replaceChildren(...options);
  select.value="";
  select.disabled=options.length===1;
}
function updateDownload(){
  const id=$("#quality").value || info.best_video_id;
  const video=info.formats.find(f=>f.kind==="video" && f.id===id);
  const available=video && (video.has_audio || info.best_audio_id);
  $("#download").disabled=submitting || !available || !$("#timeError").hidden;
  $("#download").textContent=submitting ? "Starting…" : "Download";
}

$("#quality").onchange=updateDownload;

function syncRange(edge){
  pause();
  message("#timeError");
  const pct = n=> (duration ? 100*n/duration : 0)+"%";
  for(const [id,value] of [["start",start],["end",end]]){
    const el = $("#"+id);
    el.max = duration;
    el.value = value;
    el.setAttribute("aria-valuetext",stamp(value));
  }
  $("#start").style.zIndex = start > 0 && end===duration ? 1 : 0;
  $("#from").value = stamp(start);
  $("#to").value = stamp(end);
  $("#span").style.left = pct(start);
  $("#span").style.right = pct(duration-end);
  const target = edge==="end" ? Math.max(start,end-100) : start;
  $("#cursor").style.left = pct(target);
  $("#preview").disabled = !playerReady;
  if(playerReady && edge){
    // Avoid sending a network seek for every pixel of a drag.
    seekTimer = setTimeout(()=>{
      if(nativeVideo){
        localRange(target,Math.min(end,target+500),false);
        return;
      }
      player.seekTo(target/1000,true);
      player.pauseVideo();
    },nativeVideo ? 250 : 100);
  }
  $("#summary").textContent = [info.uploader, duration && (isClip()?"Clip · ":"")+stamp(end-start)].filter(Boolean).join(" · ");
  updateDownload();
}
for(const edge of ["start","end"]){
  $("#"+edge).onkeydown = event=>{
    const direction = {ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1}[event.key];
    if(!direction) return;
    event.preventDefault();
    const step = event.shiftKey ? 1000 : 100;
    event.target.value = Number(event.target.value) + direction * step;
    event.target.dispatchEvent(new Event("input"));
  };
  $("#"+edge).oninput = e=>{
    const n = +e.target.value;
    if(edge==="start") start=Math.min(n,end-100);
    else end=Math.max(n,start+100);
    syncRange(edge);
  };
}
function commitTimes(edge){
  const a=parseTime($("#from").value), b=parseTime($("#to").value);
  if(!(a>=0 && b-a>=100 && b<=duration)){
    message("#timeError","Use mm:ss or seconds. Select at least 0.1 seconds within "+stamp(duration)+".");
    $("#download").disabled = $("#preview").disabled = true;
    return false;
  }
  start=a; end=b; syncRange(edge);
  return true;
}
for(const [id,edge] of [["#from","start"],["#to","end"]]){
  $(id).onchange = ()=>commitTimes(edge);
  $(id).onkeydown = e=>{if(e.key==="Enter") e.target.blur();};
}
$("#reset").onclick = ()=>{start=0;end=duration;syncRange("start");};
$("#url").oninput = ()=>{if(info) clearEditor();notice("");};
$("#inspect").onsubmit = async event=>{
  event.preventDefault();
  clearEditor();
  notice("");
  $("#url").readOnly = $("#inspectButton").disabled = true;
  $("#inspectButton").textContent = "Inspecting…";
  try{
    info = await api("/api/inspect",{method:"POST",body:JSON.stringify({url:$("#url").value.trim()})});
    start=0; end=duration=Math.round(info.duration*1000)||0;
    $("#title").textContent = info.title;
    $("#trim").hidden = duration<100;
    populateQualities();
    $("#editor").hidden = false;
    syncRange();
    mountPlayer(info);
  }catch(error){notice(error.message);}
  finally{
    $("#url").readOnly = $("#inspectButton").disabled = false;
    $("#inspectButton").textContent="Inspect link";
  }
};
$("#export").onsubmit = async event=>{
  event.preventDefault();
  if(!info || submitting || !$("#timeError").hidden || !$("#rights").checked) return;
  const source = info;
  const body = {inspection_id:info.inspection_id,rights_confirmed:$("#rights").checked,
    output:$("#output").value,
    ...($("#quality").value ? {format_id:$("#quality").value} : {}),
    ...(isClip()?{start_ms:start,end_ms:end}:{})};
  submitting = true;
  updateDownload();
  pause();
  // Release any preview buffering before the full-quality transfer starts.
  if(nativeVideo && !stillFrame) localRange(start,Math.min(start+500,end),false);
  message("#exportError");
  try{
    // A long preview can outlast the server's 15-minute inspection cache.
    let job;
    try{
      job = await api("/api/downloads",{method:"POST",body:JSON.stringify(body)});
    }catch(error){
      if(error.status!==410) throw error;
      const fresh = await api("/api/inspect",{method:"POST",body:JSON.stringify({url:source.url})});
      if(info!==source || fresh.video_id!==source.video_id) return;
      source.inspection_id = body.inspection_id = fresh.inspection_id;
      job = await api("/api/downloads",{method:"POST",body:JSON.stringify(body)});
    }
    current.add(job.id);
    if(info===source) $("#rights").checked=false;
    await refreshJobs();
    $("#queue").scrollIntoView({block:"nearest"});
  }catch(error){if(info===source) message("#exportError",error.message);else toast(error.message);}
  finally{submitting=false;if(info)updateDownload();}
};


function jobMarkup(job){
  const {status,selection:s,format:f}=job;
  const active=!terminal.has(status);
  const clip=s.start_ms!=null ? stamp(s.start_ms)+" – "+stamp(s.end_ms) : "";
  const format=job.local && s.output==="original" ? "MKV" : s.output==="mp4-h264" ? "MP4" : s.output.toUpperCase();
  const meta=[clip,qualityLabel(f),format,
    job.saved_size && bytes(job.saved_size),
    job.artifacts[0] && bytes(job.artifacts[0].size),new Date(job.created_at).toLocaleDateString()];
  const links = !job.local && status==="completed" ? job.artifacts.map((file,index)=>
    `<a class="save" href="/api/jobs/${job.id}/files/${index}" download="${escapeHTML(file.name)}">${index?escapeHTML(file.kind):"Save file"}</a>`).join("") : "";
  const playback = !job.local && status==="completed" && clip ?
    `<button data-action="preview" data-mode="${s.mode}">Preview</button>` : "";
  const retry = ["interrupted","cancelled","failed"].includes(status);
  const canTrimLocally = retry && job.local && clip && s.mode==="video" && ["original","mp4"].includes(s.output);
  const statusText = job.saved_name ? "Saved to Downloads/"+job.saved_name : status==="completed" ? "" : job.message;
  return `<article class="job" data-job="${job.id}">
    <div class="details"><strong>${escapeHTML(job.title)}</strong>
      <div class="meta">${escapeHTML(meta.filter(Boolean).join(" · "))}</div>
      ${active?`<progress max="100" ${job.progress ? `value="${Number(job.progress)}"`:""} aria-label="Progress"></progress>`:""}
      <div class="meta">${escapeHTML(statusText)}${active && job.speed ? " · "+(job.speed*8/1e6).toFixed(1)+" Mbps":""}</div>
    </div>
    <div class="actions">${playback}${links}
      ${canTrimLocally?'<button data-action="trim-local">Trim locally</button>':""}
      ${retry?'<button data-action="retry">Retry</button>':""}
      ${active?'<button data-action="cancel">Cancel</button>':'<button data-action="delete">Remove</button>'}
    </div>
  </article>`;
}
function render(){
  const history=location.hash==="#history";
  $("#downloads").hidden=history;
  $("#history").hidden=!history;
  for(const a of document.querySelectorAll("nav a")){
    if(a.hash===(history?"#history":"#downloads")) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  }
  if(history && playerReady) pause();
  const available = jobs.filter(j=>j.status!=="expired");
  $("#jobs").innerHTML=available.map(jobMarkup).join("") || '<p class="empty">No downloads yet.</p>';
  $("#queue").innerHTML=available.filter(j=>current.has(j.id)||!terminal.has(j.status)).map(jobMarkup).join("");
}
window.onhashchange=render;
let revision=0;
async function refreshJobs(){
  const id=++revision;
  const data=await api("/api/jobs");
  if(id!==revision) return;
  for(const job of data.jobs) if(!terminal.has(job.status)) current.add(job.id);
  if(JSON.stringify(jobs)!==JSON.stringify(data.jobs)){
    jobs=data.jobs;
    render();
  }
}
const media = $("#playback video");
$("#playback").onclose = ()=>{
  media.pause();
  media.removeAttribute("src");
  media.load();
};
media.onerror = ()=>{
  if(!media.hasAttribute("src")) return;
  $("#playback").close();
  toast("Playback failed. Try Save file.");
};
document.addEventListener("click",async event=>{
  const action=event.target.closest("[data-action],a.save");
  if(!action) return;
  event.preventDefault();
  const job=action.closest("[data-job]").dataset.job;
  const op=action.dataset.action;
  if(op==="trim-local" && !confirm("Download the full video and audio temporarily, then save only the selected clip? This uses more data and disk space.")) return;
  if(op==="delete" && !confirm("Remove this history entry? Saved files in Downloads will stay on your Mac.")) return;
  try{
    if(op==="preview"){
      action.disabled=true;
      const ticket=await api("/api/jobs/"+job+"/files/0/ticket",{method:"POST"});
      pause();
      $("#playback").classList.toggle("audio",action.dataset.mode==="audio");
      $("#playback").showModal();
      media.src=ticket.url;
      // Some browsers require the user to start playback with the native controls.
      media.play().catch(()=>{});
      return;
    }
    if(!op){
      const ticket=await api(action.getAttribute("href")+"/ticket",{method:"POST"});
      const target=document.createElement("a");
      target.href=ticket.url;
      target.download=action.download;
      document.body.append(target);target.click();target.remove();
      return;
    }
    action.disabled=true;
    const endpoint=op==="trim-local"?"/retry?from_disk=true":op==="delete"?"":"/"+op;
    await api("/api/jobs/"+job+endpoint,{method:op==="delete"?"DELETE":"POST"});
    if(op==="retry" || op==="trim-local") current.add(job);
    await refreshJobs();
  }catch(error){toast(error.message);}
  finally{action.disabled=false;}
});
$("#access-form").onsubmit=async event=>{
  event.preventDefault();
  try{
    await api("/api/session",{method:"POST",body:JSON.stringify({key:$("#access-key").value})});
    accessToken=$("#access-key").value;
    $("#access-key").value="";
    $("#access-dialog").close();
    await refreshJobs();
  }catch(error){message("#access-error",error.message);}
};
async function poll(){
  try{if(!$("#access-dialog").open) await refreshJobs();}
  catch(error){if(!$("#access-dialog").open) toast("Cannot reach the download server.");}
  setTimeout(poll,document.hidden?10000:jobs.some(j=>!terminal.has(j.status))?1000:5000);
}
render();
poll();
