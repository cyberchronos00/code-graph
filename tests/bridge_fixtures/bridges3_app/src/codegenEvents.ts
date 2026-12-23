import { NativeEventEmitter, NativeModules } from 'react-native';

const emitter = new NativeEventEmitter(NativeModules.ColorBox);

export function watchChange(cb: () => void) {
  emitter.addListener('onChange', cb);
}
