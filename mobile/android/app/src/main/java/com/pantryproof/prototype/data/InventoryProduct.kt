package com.pantryproof.prototype.data

import java.math.BigDecimal
import java.time.LocalDate
import java.util.Locale

/** A read-only product projection over independently stored stock batches. */
internal data class InventoryProduct(val batches: List<InventoryItem>) {
    private val first = batches.first()
    val id: String = first.id
    val name: String = first.name
    val unit: InventoryUnit = first.unit
    val category: InventoryCategory = first.household.category
    val minimumStock: BigDecimal? = first.household.minimumStock
    val quantity: BigDecimal = batches.sumOf(InventoryItem::quantity)
    val quantityLabel: String get() = unit.quantityLabel(quantity)
    val earliestExpiry: LocalDate? = if (batches.size == 1) first.household.expiryDate else
        batches.asSequence().filter { it.quantity.signum() > 0 }.mapNotNull { it.household.expiryDate }.minOrNull()

    fun warnings(today: LocalDate): List<InventoryWarning> =
        first.copy(quantity = quantity, household = first.household.copy(expiryDate = earliestExpiry)).warnings(today)

    companion object {
        // Require explicit mass or volume in the literal description. A bare product name gives
        // no package evidence, and a number inside a product code is not a package size.
        private val packageSize = Regex("""(?:^|[\s(])([0-9]+(?:[.,][0-9]+)?)\s*(?:kg|mg|g|ml|cl|l|oz|lbs?)\b""")
        private val whitespace = Regex("""[\s\p{Z}]+""")

        private data class Key(
            val name: String,
            val unit: InventoryUnit,
            val category: InventoryCategory,
            val minimumStock: BigDecimal?,
        )

        fun normalize(text: String): String = text.trim().replace(whitespace, " ").lowercase(Locale.ROOT)

        fun group(rows: List<InventoryItem>): List<InventoryProduct> =
            rows.groupBy { productKey(it) ?: it.id }.values.map(::InventoryProduct)

        private fun productKey(row: InventoryItem): Key? {
            val purchased = row.id.startsWith(ManualInventoryStore.ROW_PREFIX) ||
                row.id.startsWith(ManualInventoryStore.LIVE_ROW_PREFIX)
            if (!purchased || row.unit == InventoryUnit.UNKNOWN) return null
            val name = normalize(row.name)
            val hasSize = packageSize.findAll(name).any { match -> match.groupValues[1].any { it in '1'..'9' } }
            val hasProductText = packageSize.replace(name, "").any(Char::isLetterOrDigit)
            if (!hasSize || !hasProductText) return null
            return Key(name, row.unit, row.household.category, row.household.minimumStock?.stripTrailingZeros())
        }
    }
}
