class Capture extends AudioWorkletProcessor {
  process(inputs) {
    const chunk = inputs[0]?.[0];
    if (chunk?.length) this.port.postMessage(chunk.slice());
    return true;
  }
}
registerProcessor('capture', Capture);
