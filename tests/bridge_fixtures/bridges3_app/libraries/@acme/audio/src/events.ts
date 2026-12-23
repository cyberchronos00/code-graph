import { DeviceEventEmitter } from 'react-native';

export const CallsNativeEvents = {
  AudioRouteChanged: 'AudioRouteChanged',
  SplitViewChanged: 'SplitViewChanged',
};

export function watchRoute(cb: () => void) {
  DeviceEventEmitter.addListener(CallsNativeEvents.AudioRouteChanged, cb);
}

export function watchSwitch(event: string, cb: () => void) {
  switch (event) {
    case CallsNativeEvents.SplitViewChanged:
      DeviceEventEmitter.addListener(event, cb);
      break;
  }
}
