// One mono PCM16 reply. The turn message marks the end of the stream.
export class ReplyAudio {
  constructor(context, rate, onPlaying, onDone) {
    this.context = context;
    this.rate = rate;
    this.onPlaying = onPlaying;
    this.onDone = onDone;
    this.sources = new Set();
    this.nextTime = 0;
    this.firstTime = null;
    this.played = false;
    this.complete = false;
    this.failure = null;
    this.checkOutput = this.checkOutput.bind(this);
    this.stateChanged = () => {
      if (context.state !== 'running') this.fail('interrupted');
    };
    context.addEventListener('statechange', this.stateChanged);
  }

  append(bytes) {
    if (this.failure) return;
    const ctx = this.context;
    if (ctx.state !== 'running') { this.fail('blocked'); return; }
    try {
      const pcm = new Int16Array(bytes);
      const buffer = ctx.createBuffer(1, pcm.length, this.rate);
      const samples = buffer.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 32768;
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(ctx.destination);
      this.sources.add(source);
      source.onended = () => {
        source.disconnect();
        this.sources.delete(source);
        this.finishIfReady();
      };
      const start = Math.max(ctx.currentTime, this.nextTime);
      source.start(start);
      this.nextTime = start + buffer.duration;
      if (this.firstTime === null) {
        this.firstTime = start;
        this.checkOutput();
      }
    } catch { this.fail('error'); }
  }

  checkOutput() {
    // The output clock advances when samples reach the device, after scheduling.
    const ctx = this.context;
    const stamp = ctx.getOutputTimestamp?.();
    const outputTime = stamp ? stamp.contextTime : ctx.currentTime - (ctx.outputLatency || ctx.baseLatency || 0);
    if (outputTime <= this.firstTime) {
      this.timer = setTimeout(this.checkOutput, 5);
      return;
    }
    this.played = true;
    this.onPlaying();
    this.finishIfReady();
  }

  finishIfReady() {
    if (this.complete && (this.failure || (this.played && this.sources.size === 0))) {
      this.dispose();
      this.onDone(this.failure || 'ended');
    }
  }

  end() {
    this.complete = true;
    this.finishIfReady();
  }

  fail(outcome) {
    this.failure = outcome;
    this.dispose();
    this.finishIfReady();
  }

  dispose() {
    clearTimeout(this.timer);
    this.context.removeEventListener('statechange', this.stateChanged);
    for (const source of this.sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    this.sources.clear();
  }
}
