package app

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class Editor(private val scope: CoroutineScope) {
    var text = ""
    private var isApplyingRemote = false

    fun onTextChanged() {
        if (isApplyingRemote) return
        upload(text)
    }

    fun applyRemote(value: String) {
        isApplyingRemote = true
        text = value
        isApplyingRemote = false
    }

    fun refresh() {
        scope.launch {
            val value = withContext(Dispatchers.IO) { fetchText() }
            text = value
        }
    }

    private fun upload(value: String) {}
    private suspend fun fetchText(): String = ""
}

class GuardedEditor(private val scope: CoroutineScope) {
    var text = ""
    private var isApplyingRemote = false

    fun onTextChanged() {
        if (isApplyingRemote) return
        upload(text)
    }

    fun applyRemote(value: String) {
        isApplyingRemote = true
        text = value
        isApplyingRemote = false
    }

    fun refresh() {
        scope.launch {
            val value = withContext(Dispatchers.IO) { fetchText() }
            isApplyingRemote = true
            text = value
            isApplyingRemote = false
        }
    }

    private fun upload(value: String) {}
    private suspend fun fetchText(): String = ""
}

annotation class Composable
fun remember(block: () -> Any) = Any()
fun mutableStateOf(x: String) = x
fun mutableStateOf(x: Boolean) = x

@Composable
fun EditorScreen() {
    var text by remember { mutableStateOf("") }
    var isApplyingRemote by remember { mutableStateOf(false) }
    fun onTextChanged() {
        if (isApplyingRemote) return
        upload(text)
    }
    fun applyRemote(value: String) {
        isApplyingRemote = true
        text = value
        isApplyingRemote = false
    }
    fun refresh() {
        scope.launch {
            val value = withContext(Dispatchers.IO) { fetchText() }
            text = value
        }
    }
}

@Composable
fun GuardedEditorScreen() {
    var text by remember { mutableStateOf("") }
    var isApplyingRemote by remember { mutableStateOf(false) }
    fun onTextChanged() {
        if (isApplyingRemote) return
        upload(text)
    }
    fun applyRemote(value: String) {
        isApplyingRemote = true
        text = value
        isApplyingRemote = false
    }
    fun refresh() {
        scope.launch {
            val value = withContext(Dispatchers.IO) { fetchText() }
            isApplyingRemote = true
            text = value
            isApplyingRemote = false
        }
    }
}

object scope { fun launch(block: suspend () -> Unit) {} }
fun withContext(d: Any, block: () -> String) = ""
object Dispatchers { val IO = 0 }
fun upload(t: String) {}
fun fetchText() = ""
