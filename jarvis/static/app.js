import { ReplyAudio } from './reply-audio.js';
const el = id => document.getElementById(id);
const sampleRate = 24000;
const maxSeconds = 30;
let socket, busy = false, ready = false, mic, playback;
let profiles = [];
let submittedAt;
function controls() {
  const disabled = !ready || busy;
  el('talk').disabled = disabled;
  el('message').disabled = el('send').disabled = disabled || Boolean(mic);
  el('talk').textContent = mic ? (mic.recording ? 'Stop and send' : 'Cancel') : 'Talk';
  el('talk').classList.toggle('active', Boolean(mic?.recording));
  el('profile').disabled = Boolean(socket);
  el('session').textContent = socket ? 'End session' : 'Start session';
}
const usd = new Intl.NumberFormat('en-US', {
  style: 'currency', currency: 'USD', maximumFractionDigits: 10
});
function costBreakdown(calls, knownCost) {
  const details = document.createElement('details');
  details.className = 'turn-cost';
  const summary = document.createElement('summary');
  const unknown = calls.filter(call => call.calculated_usd === null).length;
  let total = usd.format(knownCost);
  if (unknown === calls.length && unknown > 0) total = 'Unknown';
  else if (unknown) total += ` known + ${unknown} unpriced`;
  summary.textContent = `Turn cost · ${total}`;
  details.append(summary);
  if (!calls.length) {
    const note = document.createElement('small');
    note.textContent = 'No provider calls';
    details.append(note);
    return details;
  }
  const list = document.createElement('dl');
  for (const call of calls) {
    const label = document.createElement('dt');
    label.textContent = call.stage;
    const model = document.createElement('small');
    model.textContent = call.model;
    label.append(model);
    const amount = document.createElement('dd');
    amount.textContent = call.calculated_usd === null ? 'Unknown' : usd.format(call.calculated_usd);
    list.append(label, amount);
  }
  details.append(list);
  return details;
}
function line(who, message, detail) {
  el('empty')?.remove();
  const name = document.createElement('b'), p = document.createElement('p');
  name.textContent = who; p.textContent = message;
  const entry = document.createElement('div');
  entry.append(name,p);
  if (detail) entry.append(detail);
  el('log').append(entry);
  (detail || p).scrollIntoView({block:'nearest'});
}
function hint() {
  el('hint').textContent = profiles.find(p => p.id === el('profile').value)?.provider === 'local'
    ? 'Offline simulator. Type commands to test actions, or press Talk to test audio capture.'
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
  submittedAt = performance.now();
  socket.send(value);
}
function stopCapture(submit) {
  const current = mic;
  if (!current) return;
  mic = null;
  clearTimeout(current.timeout);
  clearInterval(current.countdown);
  current.stream?.getTracks().forEach(track => track.stop());
  current.node?.disconnect();
  current.ctx?.close();
  controls();
  if (!ready) return;
  if (!submit || !current.recording || socket?.readyState !== WebSocket.OPEN) {
    el('status').textContent = 'Recording canceled';
    return;
  }
  if (current.samples < sampleRate / 10) {
    el('status').textContent = 'Recording too short. Press Talk to try again.';
    return;
  }
  send(current.audio.slice(0, current.samples).buffer);
}
async function record() {
  if (!ready || busy || mic) return;
  const current = mic = {audio: new Int16Array(sampleRate * maxSeconds), samples: 0};
  controls();
  el('status').textContent = 'Starting microphone…';
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true}});
    if (current !== mic) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    current.stream = stream;
    const ctx = current.ctx = new AudioContext({sampleRate});
    await ctx.audioWorklet.addModule('/mic.js');
    if (current !== mic) return;
    const node = current.node = new AudioWorkletNode(ctx, 'capture');
    const mute = ctx.createGain();
    mute.gain.value = 0;
    node.connect(mute).connect(ctx.destination);
    await ctx.resume();
    if (current !== mic) return;
    node.port.onmessage = ({data}) => {
      if (current !== mic) return;
      for (const value of data) {
        current.audio[current.samples++] = Math.max(-1, Math.min(1, value)) * 32767;
        if (current.samples === current.audio.length) {
          stopCapture(true);
          return;
        }
      }
    };
    ctx.createMediaStreamSource(stream).connect(node);
    current.recording = true;
    el('status').textContent = 'Recording…';
    controls();
    const deadline = performance.now() + maxSeconds * 1000;
    current.countdown = setInterval(() => {
      const seconds = Math.ceil((deadline - performance.now()) / 1000);
      if (seconds > 0 && seconds <= 5) el('status').textContent = `Sending in ${seconds}s…`;
    }, 1000);
    current.timeout = setTimeout(() => stopCapture(true), maxSeconds * 1000);
  } catch {
    if (current !== mic) return;
    stopCapture(false);
    el('status').textContent = 'Microphone unavailable. Check browser permission.';
  }
}
const talk = el('talk');
talk.onclick = () => { if (mic) stopCapture(true); else record(); };
talk.onkeydown = event => {
  if (event.repeat && ['Enter', ' '].includes(event.key)) event.preventDefault();
};
window.addEventListener('blur', () => { if (mic?.recording) stopCapture(false); });
document.addEventListener('visibilitychange', () => { if (document.hidden) stopCapture(false); });
el('confirm').onclick = () => {
  if (!ready || !confirmation || socket.readyState !== WebSocket.OPEN) return;
  const {action, request_id} = confirmation;
  clearConfirmation();
  socket.send(JSON.stringify({type:'confirm', action, request_id}));
};
document.querySelector('form').onsubmit = e => {e.preventDefault(); const input=el('message');
  if (input.value.trim() && !mic) {send(JSON.stringify({text:input.value.trim()})); input.value='';}
};
el('session').onclick = () => {
  if (socket) {stopCapture(false); socket.close(); return;}
  el('log').replaceChildren(); el('cost').textContent='—'; el('coverage').textContent='';
  const profile = el('profile').value;
  const live = profiles.find(p => p.id === profile)?.provider === 'openai';
  // Unlock playback from the user's Start session gesture.
  const output = live ? new AudioContext({latencyHint:'interactive'}) : null;
  output?.resume().catch(() => {});
  const ws = socket = new WebSocket('ws://'+location.host+'/ws/'+encodeURIComponent(profile)+(live?'?audio=pcm16':''));
  ws.binaryType = 'arraybuffer';
  let stream;
  function report(turnId, event) {
    if (ws.readyState !== WebSocket.OPEN) return;
    const message = {type:'playback', turn_id:turnId, event};
    if (event === 'playing') message.send_to_playback_ms = Math.round(performance.now() - submittedAt);
    ws.send(JSON.stringify(message));
  }
  controls(); el('status').textContent='Connecting…';
  let replyTurn;
  ws.onmessage = async e => {
    if (typeof e.data !== 'string') {
      if (stream) { stream.append(e.data); return; }
      const url = URL.createObjectURL(new Blob([e.data], {type:'audio/wav'}));
      const audio = playback = new Audio(url);
      const turnId = replyTurn;
      let done = false;
      const finish = event => {
        if (done) return;
        done = true; report(turnId, event); URL.revokeObjectURL(url);
        if (socket===ws) idle();
      };
      audio.onplaying = () => { if (!done) report(turnId, 'playing'); };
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
    if (m.type==='audio_start') {
      stream = new ReplyAudio(output, m.rate, () => {
        el('status').textContent = 'Playing reply';
        report(m.turn_id, 'playing');
      }, outcome => {
        report(m.turn_id, outcome);
        if (outcome !== 'ended') line('Playback', 'The browser could not finish playing the reply.');
        stream = null;
        idle();
      });
    }
    if (m.type==='turn') {
      replyTurn = m.turn_id;
      line('You',m.user); line('Jarvis',m.reply,costBreakdown(m.calls, m.turn_known_usd)); state(m.state);
      el('cost').textContent='$'+Number(m.cost).toFixed(6);
      el('coverage').textContent=m.unknown ? m.unknown+' calls with unknown cost' : 'Known AI service usage';
      if (stream) stream.end();
      else if (m.has_audio) el('status').textContent='Playing reply';
      else idle();
    }
    if (m.type==='confirmed') {state(m.state); line('Helmet simulator',m.state.status+' · '+m.state.faceplate);}
    if (m.type==='error') {stream?.dispose(); stream=null; line('Session',m.message); idle();}
  };
  ws.onclose = ()=>{stream?.dispose(); output?.close(); socket=null; ready=false; busy=false; stopCapture(false); playback?.pause();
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
