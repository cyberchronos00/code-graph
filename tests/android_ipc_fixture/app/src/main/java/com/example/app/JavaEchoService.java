package com.example.app;

import android.app.Service;
import android.content.Intent;
import android.os.Handler;
import android.os.IBinder;
import android.os.Message;
import android.os.Messenger;

public class JavaEchoService extends Service {
    static final int MSG_JAVA = 7;

    private static class EchoHandler extends Handler {
        @Override
        public void handleMessage(Message msg) {
            switch (msg.what) {
                case MSG_JAVA:
                    break;
                default:
                    break;
            }
        }
    }

    private final Messenger messenger = new Messenger(new EchoHandler());

    @Override
    public IBinder onBind(Intent intent) {
        return messenger.getBinder();
    }
}
