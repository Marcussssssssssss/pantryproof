package com.pantryproof.prototype.ui

import com.pantryproof.prototype.data.InventoryCategory
import com.pantryproof.prototype.data.InventoryItem

/** Keep category headers in first-seen inventory order, independent of sorting or filtering. */
internal fun <T> sageCategoryGroups(
    inventory: List<InventoryItem>,
    projected: List<T>,
    categoryOf: (T) -> InventoryCategory,
): Map<InventoryCategory, List<T>> {
    val byCategory = projected.groupBy(categoryOf)
    val categoryOrder = inventory.map { it.household.category }.distinct()
    return buildMap {
        categoryOrder.forEach { category -> byCategory[category]?.let { put(category, it) } }
    }
}
