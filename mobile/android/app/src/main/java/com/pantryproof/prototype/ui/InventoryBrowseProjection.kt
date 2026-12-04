package com.pantryproof.prototype.ui

import com.pantryproof.prototype.data.InventoryItem
import com.pantryproof.prototype.data.InventoryProduct
import com.pantryproof.prototype.data.ManualInventoryStore
import java.math.BigDecimal
import java.util.Locale

/** Session UI controls only. Projects stock or product rows without changing saved inventory. */
internal class InventoryBrowseProjection(
    var query: String = "",
    var sort: Sort = Sort.ORIGINAL,
    var source: Source = Source.ALL,
) {
    enum class Sort { ORIGINAL, NAME, QUANTITY_ASCENDING, QUANTITY_DESCENDING }
    enum class Source { ALL, BASELINE, RECEIPT_PREVIEW, MANUAL, LIVE, STANDALONE }

    fun project(inventory: List<InventoryItem>): List<InventoryItem> =
        browse(inventory, InventoryItem::name, InventoryItem::quantity) { sourceOf(it) == source }

    fun projectProducts(products: List<InventoryProduct>): List<InventoryProduct> =
        browse(products, InventoryProduct::name, InventoryProduct::quantity) { product ->
            product.batches.any { sourceOf(it) == source }
        }

    private fun <T> browse(
        entries: List<T>,
        name: (T) -> String,
        quantity: (T) -> BigDecimal,
        matchesSource: (T) -> Boolean,
    ): List<T> {
        val needle = InventoryProduct.normalize(query)
        val matches = entries.withIndex().filter {
            InventoryProduct.normalize(name(it.value)).contains(needle) &&
                (source == Source.ALL || matchesSource(it.value))
        }
        val ordered = when (sort) {
            Sort.ORIGINAL -> matches
            Sort.NAME -> matches.sortedWith(
                compareBy<IndexedValue<T>> { name(it.value).lowercase(Locale.ROOT) }
                    .thenBy { it.index },
            )
            Sort.QUANTITY_ASCENDING -> matches.sortedWith(
                compareBy<IndexedValue<T>> { quantity(it.value) }.thenBy { it.index },
            )
            Sort.QUANTITY_DESCENDING -> matches.sortedWith(
                compareByDescending<IndexedValue<T>> { quantity(it.value) }.thenBy { it.index },
            )
        }
        return ordered.map { it.value }
    }

    companion object {
        fun sourceOf(item: InventoryItem): Source = when {
            item.id.startsWith(PantryUiState.MANUAL_ROW_PREFIX) -> Source.MANUAL
            item.id.startsWith(ManualInventoryStore.LIVE_ROW_PREFIX) -> Source.LIVE
            item.id.startsWith(ManualInventoryStore.STANDALONE_ROW_PREFIX) -> Source.STANDALONE
            item.id.startsWith("receipt-") -> Source.RECEIPT_PREVIEW
            else -> Source.BASELINE
        }
    }
}
