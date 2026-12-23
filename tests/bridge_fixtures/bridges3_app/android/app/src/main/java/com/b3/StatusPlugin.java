package com.b3;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.annotation.CapacitorPlugin;

@CapacitorPlugin(name = "StatusBar")
public class StatusPlugin extends Plugin {
    public void watch() {
        listen((eventName, info) -> notifyListeners(eventName, info));
    }

    private void listen(Listener cb) {}

    public void fire(Listener cb, JSObject info) {
        cb.onEvent("statusBarVisibilityChanged", info);
        emit("statusBarVisibilityChanged");
    }

    private void emit(String name) {
        // call site that hands a literal event name to the callback path
        notifyListeners(name, new JSObject());
    }

    interface Listener {
        void onEvent(String eventName, JSObject info);
    }
}
