package app

class DetailViewModel(private val scope: Scope, seed: String) {
    var title: String = ""

    init {
        title = seed.trim()
    }

    fun refresh(q: String) {
        scope.launch {
            val t = withContext(io) { q.trim() }
            title = t
        }
    }
}

class QuietDetail(seed: String) {
    var title: String = ""

    init {
        title = seed.trim()
    }

    fun reset() {
        title = ""
    }
}

annotation class Composable
fun remember(block: () -> Any) = Any()
fun mutableStateOf(x: String) = x
fun LaunchedEffect(k: Any, block: () -> Unit) {}

@Composable
fun DetailScreen(seed: String) {
    var title by remember { mutableStateOf("") }
    LaunchedEffect(seed) {
        title = seed.trim()
    }
    fun refresh(q: String) {
        scope.launch {
            val t = withContext(io) { q.trim() }
            title = t
        }
    }
}

@Composable
fun QuietDetailScreen(seed: String) {
    var title by remember { mutableStateOf("") }
    LaunchedEffect(seed) {
        title = seed.trim()
    }
}

object scope { fun launch(block: suspend () -> Unit) {} }
fun withContext(d: Any, block: () -> String) = ""
object io
class Scope
