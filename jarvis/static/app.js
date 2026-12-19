const el = id => document.getElementById(id);
let socket, busy = false, ready = false, held = false, mic, playback, timeout;
let profiles = [];
function controls() {
  const disabled = !ready || busy;
  for (const id of ['talk','message','send']) el(id).disabled = disabled;
  el('profile').disabled = Boolean(socket);
  el('session').textContent = socket ? 'End session' : 'Start session';
}
function line(who, message) {
  el('empty')?.remove();
  const name = document.createElement('b'), p = document.createElement('p');
  name.textContent = who; p.textContent = message;
  el('log').append(name,p); p.scrollIntoView({block:'nearest'});
}
function hint() {
  el('hint').textContent = profiles.find(p => p.id === el('profile').value)?.provider === 'local'
    ? 'Offline simulator. Type commands to test actions, or hold to test audio capture.'
    : 'Live voice session. Provider usage is billable.';
}
let confirmation, expiryTimer;
function clearConfirmation() {
  confirmation = null;
  clearTimeout(expiryTimer);
  el('confirm').hidden = true;
}
function state(s) {
  el('lights').textContent = s.lights ? 'On' : 'Off';
  el('plate').textContent = s.faceplate;
  clearConfirmation();
  if (s.confirmation) {
    confirmation = s.confirmation;
    el('confirm').textContent = confirmation.action === 'open_helmet' ? 'Confirm open' : 'Confirm close';
    el('confirm').hidden = false;
    expiryTimer = setTimeout(clearConfirmation, confirmation.remaining_ms);
  }
}
function idle() { busy = false; el('status').textContent = 'Ready'; controls(); }
function send(value) {
  if (!ready || busy) return;
  clearConfirmation();
  busy = true; controls(); el('status').textContent = 'Processing…';
  socket.send(value);
}
function stopCapture(submit) {
  held = false; clearTimeout(timeout);
  const current = mic; mic = null;
  el('talk').classList.remove('active');
  if (!current) return;
  current.stream.getTracks().forEach(t => t.stop());
  current.node?.disconnect(); current.ctx.close();
  if (!submit || !ready) return;
  const chunks = current.chunks, length = chunks.reduce((n,c) => n+c.length,0);
  if (length < 2400) { el('status').textContent = 'Hold a little longer'; return; }
  const data = new Int16Array(Math.min(length,720000));
  let offset = 0;
  for (const chunk of chunks) {
    for (const value of chunk) {
      if (offset >= data.length) break;
      data[offset++] = Math.max(-1,Math.min(1,value))*32767;
    }
  }
  send(data.buffer);
}
let starting = false;
async function record() {
  if (!ready || busy || held || starting) return;
  starting = true; held = true;
  const activeSocket = socket;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true}});
    if (!held || socket !== activeSocket) { stream.getTracks().forEach(t=>t.stop()); return; }
    const ctx = new AudioContext({sampleRate:24000});
    const current = mic = {stream,ctx,chunks:[]};
    await ctx.audioWorklet.addModule('/mic.js');
    if (current !== mic) return;
    current.node = new AudioWorkletNode(ctx,'capture');
    current.node.port.onmessage = e => current.chunks.push(e.data);
    ctx.createMediaStreamSource(stream).connect(current.node);
    const mute = ctx.createGain(); mute.gain.value = 0;
    current.node.connect(mute).connect(ctx.destination);
    await ctx.resume();
    if (current !== mic) return;
    el('talk').classList.add('active'); el('status').textContent = 'Recording…';
    timeout = setTimeout(()=>stopCapture(true),30000);
  } catch { stream?.getTracks().forEach(t=>t.stop()); stopCapture(false); el('status').textContent = 'Microphone unavailable. Check browser permission.'; }
  finally { starting = false; }
}
const talk = el('talk');
talk.onpointerdown = e => {talk.setPointerCapture(e.pointerId); record();};
talk.onpointerup = ()=>stopCapture(true);
talk.onpointercancel = ()=>stopCapture(false);
talk.onkeydown = e => {if ([' ','Enter'].includes(e.key)) { e.preventDefault(); record(); }};
talk.onkeyup = e => {if ([' ','Enter'].includes(e.key)) {e.preventDefault(); stopCapture(true);}};
window.addEventListener('blur',()=>stopCapture(false));
el('confirm').onclick = () => {
  if (!ready || !confirmation || socket.readyState !== WebSocket.OPEN) return;
  const {action, request_id} = confirmation;
  clearConfirmation();
  socket.send(JSON.stringify({type:'confirm', action, request_id}));
};
document.querySelector('form').onsubmit = e => {e.preventDefault(); const input=el('message');
  if (input.value.trim() && !held) {send(JSON.stringify({text:input.value.trim()})); input.value='';}
};
el('session').onclick = () => {
  if (socket) {socket.close(); return;}
  el('log').replaceChildren(); el('cost').textContent='—'; el('coverage').textContent='';
  const ws = socket = new WebSocket('ws://'+location.host+'/ws/'+encodeURIComponent(el('profile').value));
  controls(); el('status').textContent='Connecting…';
  let replyTurn;
  ws.onmessage = async e => {
    if (typeof e.data !== 'string') {
      const url = URL.createObjectURL(e.data);
      const audio = playback = new Audio(url);
      const turnId = replyTurn;
      let done = false;
      const report = event => {
        if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type:'playback',turn_id:turnId,event}));
      };
      const finish = event => {
        if (done) return;
        done = true; report(event); URL.revokeObjectURL(url);
        if (socket===ws) idle();
      };
      audio.onplaying = () => { if (!done) report('playing'); };
      audio.onended = () => finish('ended');
      audio.onerror = () => finish('error');
      audio.onpause = () => { if (!audio.ended) finish('interrupted'); };
      try { await audio.play(); }
      catch (err) {
        finish(err.name==='NotAllowedError' ? 'blocked' : 'error');
        if (socket===ws) line('Playback','The browser could not play the reply.');
      }
      return;
    }
    const m=JSON.parse(e.data);
    if (m.type==='ready') {ready=true; idle(); state(m.state); el('cost').textContent='$0.00';}
    if (m.type==='turn') {
      replyTurn = m.turn_id;
      line('You',m.user); line('Jarvis',m.reply); state(m.state);
      el('cost').textContent='$'+Number(m.cost).toFixed(6);
      el('coverage').textContent=m.unknown ? m.unknown+' calls with unknown cost' : 'Known AI service usage';
      for (const c of m.calls) line(c.stage, c.model+' · '+(c.calculated_usd===null?'unknown cost':'$'+c.calculated_usd));
      if (m.has_audio) el('status').textContent='Playing reply'; else idle();
    }
    if (m.type==='confirmed') {state(m.state); line('Helmet simulator',m.state.status+' · '+m.state.faceplate);}
    if (m.type==='error') {line('Session',m.message); idle();}
  };
  ws.onclose = ()=>{socket=null; ready=false; busy=false; stopCapture(false); playback?.pause();
    clearConfirmation(); el('status').textContent='Disconnected'; controls();};
};
try {
  profiles = await (await fetch('/api/profiles')).json();
  for (const p of profiles) {
    const option = new Option(p.model+(p.available?'':' (API key required)'),p.id);
    option.disabled=!p.available; el('profile').add(option);
  }
  el('profile').value=profiles.find(p=>p.available)?.id;
  el('profile').onchange=hint; hint(); controls(); el('status').textContent='Standby';
} catch {el('status').textContent='Profiles unavailable'; el('session').disabled=true;}
