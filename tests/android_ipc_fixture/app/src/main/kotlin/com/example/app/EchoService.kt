package com.example.app

import android.app.Service
import android.content.Intent
import android.os.Handler
import android.os.IBinder
import android.os.Message
import android.os.Messenger

const val MSG_ECHO = 1
const val MSG_QUIT = 2

class EchoService : Service() {
    private val handler = object : Handler() {
        override fun handleMessage(msg: Message) {
            when (msg.what) {
                MSG_ECHO -> println(msg.arg1)
                MSG_QUIT -> stopSelf()
            }
        }
    }
    private val messenger = Messenger(handler)

    override fun onBind(intent: Intent?): IBinder = messenger.binder
}
