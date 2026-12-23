package com.b3

import io.flutter.plugin.common.BasicMessageChannel
import io.flutter.plugin.common.MethodChannel

class MainActivity {
    fun configure(messenger: Any) {
        val messages = BasicMessageChannel<String>(messenger, "samples.flutter.dev/messages")
        messages.setMessageHandler { _, reply -> reply.reply("ok") }
        val passed = MethodChannel(messenger, "samples.flutter.dev/passed")
        passed.setMethodCallHandler { call, result ->
            when (call.method) {
                "passedPing" -> result.success(null)
                "fromOther" -> result.success(null)
            }
        }
    }
}
