package com.b3;

import com.facebook.react.uimanager.SimpleViewManager;
import com.facebook.react.uimanager.ThemedReactContext;
import com.facebook.react.uimanager.annotations.ReactProp;
import android.view.View;

public class ColorBoxManager extends SimpleViewManager<View> {
    @Override
    public String getName() {
        return "ColorBox";
    }

    @Override
    public View createViewInstance(ThemedReactContext ctx) {
        return new View(ctx);
    }

    @ReactProp(name = "color")
    public void setColor(View view, String color) {
        view.setBackgroundColor(0);
    }
}
