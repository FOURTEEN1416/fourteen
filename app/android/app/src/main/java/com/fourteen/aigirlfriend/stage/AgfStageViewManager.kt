package com.fourteen.aigirlfriend.stage

import com.facebook.react.uimanager.SimpleViewManager
import com.facebook.react.uimanager.ThemedReactContext
import com.facebook.react.uimanager.annotations.ReactProp

class AgfStageViewManager : SimpleViewManager<AgfStageView>() {

  override fun getName(): String = REACT_CLASS

  override fun createViewInstance(reactContext: ThemedReactContext): AgfStageView = AgfStageView(reactContext)

  @ReactProp(name = "character")
  fun setCharacter(view: AgfStageView, character: String?) {
    view.updateCharacter(character)
  }

  @ReactProp(name = "bgColor")
  fun setBgColor(view: AgfStageView, bgColor: String?) {
    view.updateBgColor(bgColor)
  }

  @ReactProp(name = "reduceMotion", defaultBoolean = false)
  fun setReduceMotion(view: AgfStageView, reduceMotion: Boolean) {
    view.updateReduceMotion(reduceMotion)
  }

  override fun onDropViewInstance(view: AgfStageView) {
    view.releaseStage()
    super.onDropViewInstance(view)
  }

  companion object {
    const val REACT_CLASS = "AgfStage"
  }
}
