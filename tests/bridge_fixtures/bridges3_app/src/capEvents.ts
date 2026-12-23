import { registerPlugin } from '@capacitor/core';
import { DeviceEventEmitter } from 'react-native';

const Browser = registerPlugin('Browser');

export function watchBrowser(cb: () => void) {
  Browser.addListener('browserFinished', cb);
  Browser.addListener('browserPageLoaded', cb);
}

export function watchSplit(cb: () => void) {
  DeviceEventEmitter.addListener('SplitViewChanged', cb);
}
