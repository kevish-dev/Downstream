"use strict";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const state = {info:null, mode:"video", selected:null, jobs:[], health:null, view:"download", busy:false, known:new Map(), initialized:false};
const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const API_BASE = (window.DOWNSTREAM_CONFIG?.backendUrl || "").replace(/\/$/, "");
let accessToken = "";
const terminal = new Set(["completed","failed","cancelled","interrupted","expired"]);
const outputOptions = {
  video: [["mkv","MKV · source quality"],["mp4","MP4 · source codecs"],["webm","WebM · compatible streams"],["mp4-h264","MP4 · convert to H.264 + AAC"]],
  audio: [["original","Original audio · no conversion"],["mp3","MP3"],["m4a","M4A / AAC"],["opus","Opus"],["flac","FLAC"],["wav","WAV"]]
};
const outputNotes = {
  mkv:"Merges the selected streams without re-encoding. Preserves source quality; broad codec support.",
  mp4:"Keeps the source codecs. Playback support depends on your device. Choose the H.264 conversion for wider compatibility.",
  webm:"Keeps source quality. Requires VP8, VP9, or AV1 video with Opus or Vorbis audio.",
  "mp4-h264":"Converts to H.264 + AAC for wider playback support. Uses more processing time and can reduce quality. HDR is not tone-mapped; choose MKV to preserve HDR.",
  original:"Saves the available audio stream in its original container without re-encoding.",
  mp3:"Converts to MP3. This is a lossy export and cannot improve the source audio.",
  m4a:"Exports M4A / AAC. Existing compatible AAC can be kept; converting another codec can lose quality.",
  opus:"Exports Opus. Converting from another codec can lose quality.",
  flac:"Exports FLAC. A lossless output cannot recover detail missing from YouTube's source audio.",
  wav:"Exports uncompressed WAV. Files can be much larger without improving the source quality."
};

function bytes(value){
  if(value === null || value === undefined || !Number.isFinite(Number(value))) return "Unknown";
  const n = Number(value); if(n < 1024) return `${n} B`;
  const units=["KB","MB","GB","TB"]; let v=n/1024, i=0;
  while(v>=1024 && i<units.length-1){v/=1024;i++;}
  return `${v.toFixed(v>=100 ? 0 : 1)} ${units[i]}`;
}
function duration(seconds){
  if(seconds == null) return "Duration unavailable";
  const n=Math.round(Number(seconds)); const h=Math.floor(n/3600), m=Math.floor(n%3600/60), s=n%60;
  return h ? `${h}:${String(m).padStart(2,"0")}:${String(s).padStart(2,"0")}` : `${m}:${String(s).padStart(2,"0")}`;
}
function codec(value){return (value || "Unknown").split(".")[0].replace("av01","AV1").replace("vp09","VP9").replace("avc1","H.264").replace("mp4a","AAC");}
function quality(fmt){
  if(!fmt) return "No stream selected";
  if(fmt.kind === "audio") return `${fmt.bitrate ? Math.round(fmt.bitrate)+" kbps" : "Audio"} · ${codec(fmt.acodec)}`;
  return `${fmt.height ? fmt.height+"p" : "Video"}${fmt.fps ? " · "+Math.round(fmt.fps)+" fps" : ""}`;
}
function notice(message){$("#notice").textContent=message || "";$("#notice").hidden=!message;}
let toastTimer;
function toast(message){clearTimeout(toastTimer);$("#toast").textContent=message;$("#toast").hidden=false;toastTimer=setTimeout(()=>$("#toast").hidden=true,6000);}
async function api(path, options={}){
  const response=await fetch(API_BASE+path,{credentials:"same-origin",...options, headers:{"Content-Type":"application/json",...(accessToken?{"Authorization":"Bearer "+accessToken}:{}),...options.headers}});
  if(response.status===401 && path!=="/api/session"){
    if(!$("#access-dialog").open) $("#access-dialog").showModal();
    throw new Error("Enter your server access key to connect.");
  }
  if(!response.ok){
    const data=await response.json().catch(()=>({detail:`Request failed (${response.status}).`}));
    throw new Error(typeof data.detail === "string" ? data.detail : "Check your selection and try again.");
  }
  return response.status===204 ? null : response.json();
}

function setView(view){
  state.view=view;
  $("#top-view").dataset.view=view==="history"?"download":"history";$("#top-view").textContent=view==="history"?"New download":"History";
  $("#download-view").hidden=view!=="download";$("#history-view").hidden=view!=="history";
  $$(".nav-item").forEach(b=>b.classList.toggle("active",b.dataset.view===view));
  renderJobs(); window.scrollTo({top:0,behavior:"instant"});
}
$$("[data-view]").forEach(button=>button.addEventListener("click",()=>setView(button.dataset.view)));
$("#how-to-open").addEventListener("click",()=>{setView("download");$("#how-to-use").scrollIntoView({behavior:"instant",block:"start"});$("#how-to-heading").setAttribute("tabindex","-1");$("#how-to-heading").focus({preventScroll:true});});

$("#inspect-form").addEventListener("submit",async(event)=>{
  event.preventDefault(); if(state.busy) return;
  notice(""); state.busy=true;$("#inspect-button").disabled=true;$("#inspect-button").textContent="Inspecting…";
  $("#inspection-loading").hidden=false;$("#empty-state").hidden=true;$("#inspector").hidden=true;
  try{
    const info=await api("/api/inspect",{method:"POST",body:JSON.stringify({url:$("#video-url").value.trim()})});
    state.info=info;state.mode=info.best_video_id?"video":"audio"; state.selected=state.mode==="video"?info.best_video_id:info.best_audio_id;
    $("#rights").checked=false;
    $("#video-url").value=info.url;
    $("#video-title").textContent=info.title;$("#video-channel").textContent=info.uploader;
    $("#video-thumbnail").hidden=!info.thumbnail; if(info.thumbnail) $("#video-thumbnail").src=info.thumbnail;
    const top=info.formats.find(f=>f.id===info.best_video_id);
    $("#video-meta").textContent=`${duration(info.duration)} · ${info.formats.length} available streams${top?" · Up to "+quality(top):""}`;
    $("#audio-track").innerHTML=info.formats.filter(f=>f.kind==="audio").map(f=>`<option value="${escapeHTML(f.id)}">${escapeHTML((f.language?f.language+" · ":"")+quality(f))}${f.id===info.best_audio_id?" · recommended":""}</option>`).join("");
    if(info.best_audio_id) $("#audio-track").value=info.best_audio_id;
    $("#subtitles").innerHTML='<option value="">No captions</option>'+info.subtitles.map(s=>`<option value="${escapeHTML(s.id)}">${escapeHTML(s.language)} · ${s.source==="auto"?"Auto-generated":"Creator captions"}</option>`).join("");
    setMode(state.mode);$("#inspector").hidden=false;
  }catch(error){notice(error.message);state.info=null;$("#empty-state").hidden=false;}
  finally{state.busy=false;$("#inspect-button").disabled=false;$("#inspect-button").innerHTML='Inspect link <span aria-hidden="true">→</span>';$("#inspection-loading").hidden=true;}
});

function setMode(mode){
  if(!state.info) return;
  state.mode=mode;const matching=state.info.formats.filter(f=>f.kind===mode);
  if(!matching.some(f=>f.id===state.selected))state.selected=mode==="video"?state.info.best_video_id:state.info.best_audio_id;
  $$("[data-mode]").forEach(b=>{const active=b.dataset.mode===mode;b.classList.toggle("selected",active);b.setAttribute("aria-pressed",String(active));});
  $("#output-format").innerHTML=outputOptions[mode].map(([id,label])=>`<option value="${id}">${label}</option>`).join("");
  $("#format-heading").textContent=mode==="video"?"Available video streams":"Available audio streams";
  $("#quality-heading").textContent=mode==="video"?"Quality":"Bitrate";
  const heights=[...new Set(matching.map(f=>f.height).filter(Boolean))].sort((a,b)=>b-a);
  $("#quality-filter").innerHTML='<option value="all">All qualities</option>'+heights.map(h=>`<option value="${h}">${h}p</option>`).join("");
  $("#quality-filter").parentElement.hidden=mode==="audio";
  renderFormats(); updateSelection();
}
function renderFormats(){
  const filtered=state.info.formats.filter(f=>f.kind===state.mode && ($("#quality-filter").value==="all" || String(f.height)===$("#quality-filter").value));
  const best=state.mode==="video"?state.info.best_video_id:state.info.best_audio_id;
  $("#format-rows").innerHTML=filtered.map(f=>`<tr class="${f.id===state.selected?"chosen":""}" data-format="${escapeHTML(f.id)}"><td><input type="radio" name="format" value="${escapeHTML(f.id)}" aria-label="${escapeHTML(quality(f)+", "+codec(f.kind==="video"?f.vcodec:f.acodec)+", format "+f.id)}" ${f.id===state.selected?"checked":""}></td><td><span class="quality">${escapeHTML(f.kind==="video"?(f.height?f.height+"p":"Video"):(f.bitrate?Math.round(f.bitrate)+" kbps":"Audio"))}</span>${f.id===best?'<span class="tag">BEST</span>':""}<span class="subtext">${escapeHTML(f.kind==="video"?((f.fps?Math.round(f.fps)+" fps":"")+(f.dynamic_range && f.dynamic_range!=="SDR"?" · "+f.dynamic_range:"")):(f.language||"Language unspecified"))}</span></td><td>${escapeHTML(codec(f.kind==="video"?f.vcodec:f.acodec))}<span class="subtext">${escapeHTML(f.ext?.toUpperCase())} · ${escapeHTML(f.id)}${f.kind==="video"?(f.has_audio?" · includes audio":" · video only"):""}</span></td><td>${f.size_estimated&&f.size?"≈ ":""}${escapeHTML(bytes(f.size))}</td></tr>`).join("") || '<tr><td colspan="4">No streams match this selection.</td></tr>';
  $$("#format-rows tr[data-format]").forEach(row=>row.addEventListener("click",()=>{
    state.selected=row.dataset.format;
    $$("#format-rows tr[data-format]").forEach(item=>{item.classList.toggle("chosen",item.dataset.format===state.selected);item.querySelector("input").checked=item.dataset.format===state.selected;});
    updateSelection();
  }));
}
function updateSelection(){
  const fmt=state.info?.formats.find(f=>f.id===state.selected);
  $("#audio-track-label").hidden=state.mode!=="video" || !!fmt?.has_audio;
  $("#output-explanation").textContent=outputNotes[$("#output-format").value] || "";
  $("#selection-summary").textContent=fmt?quality(fmt)+" · "+$("#output-format").selectedOptions[0].textContent:"Select an available stream";
  $("#prepare-button").disabled=!fmt || !$("#rights").checked;
}
$$("[data-mode]").forEach(b=>b.addEventListener("click",()=>setMode(b.dataset.mode)));
$("#quality-filter").addEventListener("change",renderFormats);
$("#output-format").addEventListener("change",updateSelection);
$("#rights").addEventListener("change",updateSelection);
$("#best-format").addEventListener("click",()=>{
  if(!state.info)return;state.selected=state.mode==="video"?state.info.best_video_id:state.info.best_audio_id;
  $("#quality-filter").value="all";if(state.info.best_audio_id)$("#audio-track").value=state.info.best_audio_id;
  renderFormats();updateSelection();toast("Selected the engine's best available stream.");
});
$("#prepare-button").addEventListener("click",async()=>{
  if(!state.info)return;const button=$("#prepare-button");button.disabled=true;notice("");
  try{
    await api("/api/jobs",{method:"POST",body:JSON.stringify({inspection_id:state.info.inspection_id,transfer:$("#transfer-mode").value,mode:state.mode,format_id:state.selected,audio_id:$("#audio-track").value||null,output:$("#output-format").value,metadata:$("#metadata").checked,thumbnail:$("#thumbnail").checked,subtitle:$("#subtitles").value||null,rights_confirmed:$("#rights").checked})});
    toast("Added to your downloads. You can keep browsing while it prepares.");await refreshJobs();
  }catch(error){notice(error.message);}finally{updateSelection();}
});

const statusLabels={queued:"In the queue",downloading:"Downloading",processing:"Processing",verifying:"Verifying",completed:"Ready to save",failed:"Needs attention",cancelled:"Cancelled",interrupted:"Interrupted",expired:"Expired"};
function jobMarkup(job){
  const active=!terminal.has(job.status), fmt=job.format, verified=job.verified;
  let links="";
  if(job.status==="completed"){
    links=job.artifacts.map((file,index)=>`<a href="/api/jobs/${job.id}/files/${index}" download="${escapeHTML(file.name)}" class="${index?"artifact-link":"save-file"}">${index===0?"Save file ↓":escapeHTML(file.kind==="subtitle"?"Save captions ↓":"Save thumbnail ↓")}</a>`).join("");
  }
  const verification=verified ? (verified.height ? `${verified.height}p · ${Math.round(verified.fps)} fps · ${verified.audio_codec}` : `${verified.audio_codec} audio`) : "";
  return `<article class="job" data-job="${job.id}"><h3 class="job-title">${escapeHTML(job.title)}</h3><p class="job-meta">${escapeHTML(quality(fmt))} · ${escapeHTML(job.selection.output.toUpperCase())}</p><div class="job-status ${job.status}"><span>${statusLabels[job.status]||escapeHTML(job.status)}</span><span>${job.status==="downloading"?Math.round(job.progress)+"% stream":job.status==="completed"?escapeHTML(bytes(job.artifacts[0]?.size)):""}</span></div>${active?`<progress max="100" ${job.status==="downloading"?`value="${Number(job.progress)||0}"`:""} aria-label="Current stream download progress"></progress>`:""}<p class="job-message">${escapeHTML(job.message)}${job.speed?" · "+(job.speed/1e6).toFixed(2)+" MB/s ("+(job.speed*8/1e6).toFixed(2)+" Mbps)":""}${job.eta?" · "+duration(job.eta)+" left":""}${job.connections?" · "+job.connections+" connections":""}${job.downloaded?" · "+escapeHTML(bytes(job.downloaded))+" received":""}</p>${verification?`<p class="job-verified">✓ Verified ${escapeHTML(verification)}</p>`:""}<div class="job-actions">${links}${active?'<button data-action="cancel" class="cancel">Cancel</button>':""}${["failed","cancelled","interrupted"].includes(job.status)?'<button data-action="retry">Retry ↻</button>':""}${!active?'<button data-action="delete" class="delete">Remove</button>':""}</div></article>`;
}
function emptyJobs(history=false){return `<div class="queue-empty"><span class="empty-arrow" aria-hidden="true">↧</span><strong>${history?"Nothing here yet":"Your queue is clear"}</strong><p>${history?"Your download history will appear here.":"Paste a link to start your next save.<br>Progress will appear right here."}</p></div>`;}
let lastRender="";
function renderJobs(){
  const search=$("#history-search").value.toLowerCase(), filter=$("#history-filter").value;
  const fingerprint=JSON.stringify([state.jobs,search,filter,state.view]);if(fingerprint===lastRender)return;lastRender=fingerprint;
  const focused=document.activeElement;const focusJob=focused?.closest("[data-job]")?.dataset.job;const focusAction=focused?.dataset.action;
  const active=state.jobs.filter(j=>!terminal.has(j.status));
  $("#queue-count").textContent=`${active.length} active`;$("#history-count").textContent=state.jobs.length;
  const recent=[...active,...state.jobs.filter(j=>terminal.has(j.status))].slice(0,5);
  $("#recent-jobs").innerHTML=recent.length?recent.map(jobMarkup).join(""):emptyJobs();
  const matches=state.jobs.filter(j=>(j.title+" "+j.uploader).toLowerCase().includes(search) && (filter==="all" || filter==="active"&&!terminal.has(j.status) || filter==="completed"&&j.status==="completed" || filter==="failed"&&["failed","interrupted","cancelled"].includes(j.status)));
  $("#history-jobs").innerHTML=matches.length?matches.map(jobMarkup).join(""):emptyJobs(true);
  if(focusJob&&focusAction) document.querySelector(`#${state.view==="history"?"history-jobs":"recent-jobs"} [data-job="${focusJob}"] [data-action="${focusAction}"]`)?.focus({preventScroll:true});
}
async function refreshJobs(){
  const data=await api("/api/jobs");
  if(state.initialized){for(const job of data.jobs){if(state.known.get(job.id)!=="completed"&&job.status==="completed")toast(`Ready to save: ${job.title}`);}}
  state.jobs=data.jobs;state.known=new Map(data.jobs.map(j=>[j.id,j.status]));state.initialized=true;renderJobs();
}
document.addEventListener("click",async(event)=>{
  const button=event.target.closest("button[data-action]");if(!button)return;
  const job=button.closest("[data-job]").dataset.job, action=button.dataset.action;
  if(action==="delete"&&!window.confirm("Remove this job and its temporary files? Files already saved to your computer will remain."))return;
  button.disabled=true;
  try{await api(`/api/jobs/${job}${action==="delete"?"":"/"+action}`,{method:action==="delete"?"DELETE":"POST"});await refreshJobs();toast(action==="delete"?"Temporary files removed.":action==="cancel"?"Download cancelled.":"Download queued for retry.");}
  catch(error){toast(error.message);button.disabled=false;}
});
$("#history-search").addEventListener("input",renderJobs);$("#history-filter").addEventListener("change",renderJobs);
async function checkHealth(){
  const health=await api("/api/health");state.health=health;
  const dep=health.dependencies, ready=dep.ready;
  $("#connection").textContent=ready?(API_BASE?"Download server connected":"Local engine connected"):"Setup needed";$("#connection").className="connection "+(ready?"connected":"offline");
  $("#dependency-status").innerHTML=[["yt-dlp",dep.yt_dlp],["FFmpeg",dep.ffmpeg?"Available":null],["ffprobe",dep.ffprobe?"Available":null],["JavaScript runtime",dep.js_runtime],["Parallel HTTP engine",dep.aria2?"aria2 available":"Not installed: Standard fallback"]].map(([label,value])=>`<div class="dependency-row"><span>${label}</span><span class="${value?"":"missing"}">${escapeHTML(value||"Missing")}</span></div>`).join("");
  if(!ready)notice("The download engine needs setup. Open Settings to see missing dependencies, then follow the setup guide.");
}
$("#settings-open").addEventListener("click",()=>{$("#settings-dialog").showModal();checkHealth().catch(e=>toast(e.message));});
$("#settings-close").addEventListener("click",()=>$("#settings-dialog").close());
$("#access-form").addEventListener("submit",async(event)=>{
  event.preventDefault();$("#access-error").textContent="";
  try{await api("/api/session",{method:"POST",body:JSON.stringify({key:$("#access-key").value})});accessToken=$("#access-key").value;$("#access-key").value="";$("#access-dialog").close();await checkHealth();await refreshJobs();}
  catch(error){$("#access-error").textContent=error.message;}
});
document.addEventListener("click", async event=>{
  const link=event.target.closest('a[href^="/api/jobs/"]');if(!link)return;
  event.preventDefault();
  const parts=link.getAttribute("href").split("/");
  try{
    const ticket=await api(`/api/jobs/${parts[3]}/files/${parts[5]}/ticket`,{method:"POST"});
    const target=document.createElement("a");target.href=API_BASE+ticket.url;target.download=link.download;document.body.append(target);target.click();target.remove();
  }catch(error){toast(error.message);}
});
$("#access-dialog").addEventListener("cancel",event=>event.preventDefault());
async function poll(){
  try{if(!$("#access-dialog").open){if(!state.health)await checkHealth();await refreshJobs();}}
  catch(error){$("#connection").textContent="Engine disconnected";$("#connection").className="connection offline";state.health=null;}
  const active=state.jobs.some(j=>!terminal.has(j.status));
  setTimeout(poll,document.hidden?10000:active?1000:4000);
}
if(API_BASE){$("#access-dialog .muted").textContent="Enter your server access key. It stays in page memory and is not saved to localStorage.";$(".sidebar-bottom p").textContent="Prepared on your download server. Saved through your browser.";$("#settings-dialog > p").textContent="This website connects to your hosted download server.";}
renderJobs();poll();
