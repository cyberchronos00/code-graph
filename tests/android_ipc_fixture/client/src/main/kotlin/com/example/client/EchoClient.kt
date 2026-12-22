package com.example.client

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import android.os.Message
import android.os.Messenger
import com.example.app.MSG_ECHO

class EchoClient(private val context: Context) {
    private var messenger: Messenger? = null

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            messenger = Messenger(binder)
            messenger?.send(Message.obtain(null, MSG_ECHO))
            helper()
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            messenger = null
        }
    }

    fun connect() {
        val intent = Intent().apply {
            component = ComponentName("com.example.app", "com.example.app.EchoService")
        }
        context.bindService(intent, connection, Context.BIND_AUTO_CREATE)
    }

    fun helper() {
        messenger?.send(Message.obtain(null, 2))
    }
}
