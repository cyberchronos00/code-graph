package com.acme.keep;

import org.apache.cordova.CallbackContext;
import org.apache.cordova.CordovaPlugin;
import org.apache.cordova.PluginResult;
import org.json.JSONArray;

public class KeepPlugin extends CordovaPlugin {
    @Override
    public boolean execute(String action, JSONArray args, CallbackContext cb) {
        if ("listen".equals(action)) {
            PluginResult r = new PluginResult(PluginResult.Status.OK);
            r.setKeepCallback(true);
            cb.sendPluginResult(r);
            return true;
        }
        return false;
    }
}
