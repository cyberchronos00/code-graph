package com.b3

import android.view.View
import com.facebook.react.uimanager.SimpleViewManager
import com.facebook.react.uimanager.ThemedReactContext
import com.facebook.react.uimanager.annotations.ReactProp

class CodegenBoxManager : SimpleViewManager<View>() {
    override fun getName() = "CodegenBox"

    override fun createViewInstance(ctx: ThemedReactContext) = View(ctx)

    @ReactProp(name = "tint")
    fun setTint(view: View, tint: String?) {}

    fun emitChange() {
        emitOnChange(null)
    }
}
