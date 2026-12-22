package shop

import com.netflix.graphql.dgs.DgsComponent
import com.netflix.graphql.dgs.DgsData
import com.netflix.graphql.dgs.DgsMutation
import com.netflix.graphql.dgs.DgsQuery

@DgsComponent
class DgsFetcher {
    @DgsQuery
    fun dgsBooks(): String = "ok"

    @DgsMutation
    fun dgsAddBook(): String = "ok"

    @DgsData(parentType = "Book", field = "title")
    fun title(): String = "t"
}
