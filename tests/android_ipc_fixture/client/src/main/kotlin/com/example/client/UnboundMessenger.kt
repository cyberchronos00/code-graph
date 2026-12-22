package com.example.client

import android.os.IBinder
import android.os.Message
import android.os.Messenger

class UnboundMessenger {
    fun send() {
        Messenger(null as IBinder?).send(Message.obtain(null, 99))
    }
}
