package com.example.client

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import com.example.bridge.IBridge

class CollisionClient(private val context: Context) {
    private var bridge: IBridge? = null

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            val service = IBridge.Stub.asInterface(binder)
            bridge = service
            println(service.ping())
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            bridge = null
        }
    }

    fun connect() {
        val intent = Intent().apply {
            component = ComponentName("com.example.app", "com.example.app.BridgeService")
        }
        context.bindService(intent, connection, Context.BIND_AUTO_CREATE)
    }

    private fun onServiceConnected(binder: IBinder?) {
        // same name as the anonymous ServiceConnection method: must stay a different node
        println(binder)
    }
}
