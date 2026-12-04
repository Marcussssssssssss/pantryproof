package com.pantryproof.prototype.data

import java.math.BigDecimal
import java.time.LocalDate

internal data class InventoryBatchProvenance(
    val purchaseDate: LocalDate,
    val purchasedQuantity: BigDecimal,
    val storeName: String,
    val confirmationId: String,
    val purchasedUnit: InventoryUnit? = null,
)

internal fun inventoryBatchProvenance(history: List<PurchaseRecord>): Map<String, InventoryBatchProvenance> = buildMap {
    for (receipt in history) {
        val prefix = when (receipt.source) {
            PurchaseSource.MANUAL -> ManualInventoryStore.ROW_PREFIX
            PurchaseSource.SCANNED -> "${ManualInventoryStore.LIVE_ROW_PREFIX}${receipt.confirmationId}-"
        }
        for (row in receipt.rows.filter(PurchasedRow::included)) {
            put(prefix + row.id, InventoryBatchProvenance(
                receipt.date, row.quantity, receipt.store, receipt.confirmationId, row.inventoryUnit,
            ))
        }
    }
}

/** Computes the entire stock correction before publishing any updated quantity. */
internal fun adjustProductBatches(
    batches: List<InventoryItem>,
    provenance: Map<String, InventoryBatchProvenance>,
    delta: Int,
): List<InventoryItem>? {
    if (delta == 0 || batches.isEmpty()) return null
    val unit = batches.first().unit
    if (unit == InventoryUnit.UNKNOWN || batches.any { it.unit != unit }) return null

    // When purchase dates cannot be compared, the snapshot preserves the admission order.
    val oldestFirst = if (batches.all { it.id in provenance }) {
        batches.sortedBy { provenance.getValue(it.id).purchaseDate }
    } else batches
    val adding = delta > 0
    val ordered = if (adding) {
        oldestFirst.asReversed()
    } else {
        oldestFirst.sortedWith(compareBy(nullsLast<LocalDate>()) { it.household.expiryDate })
    }
    var remaining = unit.step.multiply(delta.toBigDecimal().abs())
    val changes = mutableMapOf<String, BigDecimal>()
    for (batch in ordered) {
        if (remaining.signum() == 0) break
        val room = if (adding) unit.maximum - batch.quantity else batch.quantity
        val amount = minOf(remaining, room)
        if (amount.signum() == 0) continue
        val next = if (adding) batch.quantity + amount else batch.quantity - amount
        if (!unit.stores(next)) return null
        changes[batch.id] = next
        remaining -= amount
    }
    if (remaining.signum() != 0) return null
    return batches.map { batch -> changes[batch.id]?.let { batch.copy(quantity = it) } ?: batch }
}
