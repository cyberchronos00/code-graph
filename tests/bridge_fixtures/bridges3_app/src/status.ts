import { registerPlugin } from '@capacitor/core';

const StatusBar = registerPlugin('StatusBar');

export function watchStatus(cb: () => void) {
  StatusBar.addListener('statusBarVisibilityChanged', cb);
}
