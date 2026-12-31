"""The words for every report, column and note, in English and Spanish.

One list for the screen and for the files people download, so they never differ.
"""
from __future__ import annotations

_ALL: dict[str, tuple[str, str]] = {
    # reports
    "report.sales": ("Sales", "Ventas"),
    "report.receivables": ("Money customers owe", "Dinero que deben los clientes"),
    "report.payables": ("Bills we owe", "Facturas por pagar"),
    "report.profit": ("Profit estimate", "Ganancia estimada"),
    "report.stock": ("Stock on hand", "Existencias"),
    "report.stock_movement": ("Stock movement", "Movimiento de existencias"),
    "report.stock_value": ("Stock value", "Valor de las existencias"),
    "about.sales": ("Sales for any dates, next to the same dates last year.",
                    "Ventas de cualquier período, junto a las mismas fechas del año pasado."),
    "about.receivables": ("Unpaid invoices and how late they are.", "Facturas sin cobrar y su atraso."),
    "about.payables": ("Unpaid supplier bills and how late they are.",
                       "Facturas de proveedores sin pagar y su atraso."),
    "about.profit": ("Product sales minus what the products cost today.",
                     "Ventas de productos menos lo que cuestan hoy."),
    "about.stock": ("What is on the shelf and what is due to be reordered.",
                    "Lo que hay en el estante y lo que toca volver a pedir."),
    "about.stock_movement": ("What sold in 30 days and how long the stock will last.",
                             "Lo vendido en 30 días y cuánto durarán las existencias."),
    "about.stock_value": ("What the stock on hand is worth at today's cost.",
                          "Lo que valen las existencias al costo de hoy."),
    # what a row stands for
    "customer": ("Customer", "Cliente"), "product": ("Product", "Producto"), "brand": ("Brand", "Marca"),
    "rep": ("Sales rep", "Vendedor"), "supplier": ("Supplier", "Proveedor"), "item": ("Product", "Producto"),
    # columns
    "net_sales": ("Sales", "Ventas"), "prior_sales": ("Last year", "Año pasado"), "change": ("Change", "Cambio"),
    "change_pct": ("Change %", "Cambio %"), "orders": ("Orders", "Pedidos"),
    "prior_orders": ("Orders last year", "Pedidos año pasado"),
    "open_balance": ("Total owed", "Total pendiente"), "not_due": ("Not due yet", "Aún no vence"),
    "days_1_30": ("1–30 days late", "1–30 días de atraso"), "days_31_60": ("31–60 days late", "31–60 días de atraso"),
    "days_61_90": ("61–90 days late", "61–90 días de atraso"),
    "days_91_plus": ("Over 90 days late", "Más de 90 días de atraso"),
    "no_due_date": ("No due date", "Sin vencimiento"),
    "product_sales": ("Product sales", "Ventas de productos"),
    "sales_with_cost": ("Sales with a known cost", "Ventas con costo conocido"),
    "cost": ("Estimated cost", "Costo estimado"), "profit": ("Estimated profit", "Ganancia estimada"),
    "margin_pct": ("Margin %", "Margen %"), "lines_without_cost": ("Lines without a cost", "Líneas sin costo"),
    "sku": ("SKU", "SKU"), "on_hand": ("On hand", "Disponible"), "reorder_point": ("Reorder point", "Punto de pedido"),
    "reorder_status": ("Reorder?", "¿Pedir?"), "sold_30_days": ("Sold in 30 days", "Vendido en 30 días"),
    "days_left": ("Days of stock left", "Días de existencias"), "stock_value": ("Stock value", "Valor"),
    "items_without_value": ("Products without a value", "Productos sin valor"),
    "unit_cost": ("Cost each", "Costo por unidad"),
    # reorder status
    "status.unknown": ("Not known", "Sin dato"), "status.negative": ("Below zero", "Bajo cero"),
    "status.out": ("Out of stock", "Agotado"), "status.no_point": ("No reorder point", "Sin punto de pedido"),
    "status.reorder": ("Time to reorder", "Hora de pedir"), "status.ok": ("Enough", "Suficiente"),
    # notes under a report
    "note.sales_basis": ("After credits, refunds and discounts, before sales tax. Compared with the same dates last year.",
                         "Después de créditos, reembolsos y descuentos, antes de impuestos. Comparado con las mismas fechas del año pasado."),
    "note.no_rep_field": ("QuickBooks invoices have no sales rep filled in, so sales cannot be split by rep.",
                          "Las facturas de QuickBooks no indican vendedor, así que las ventas no se pueden separar por vendedor."),
    "note.profit_basis": ("An estimate: today's purchase cost from QuickBooks, not the cost on the day of the sale. Freight and order discounts are left out.",
                          "Es una estimación: usa el costo de compra de hoy en QuickBooks, no el del día de la venta. No incluye flete ni descuentos del pedido."),
    "note.lines_without_cost": ("Invoice lines have no cost in QuickBooks. They count as sales but not as profit: {n}",
                                "Líneas de factura sin costo en QuickBooks. Cuentan como ventas, no como ganancia: {n}"),
    "note.receivables_basis": ("Unpaid invoices only. Credits and payments not yet applied to an invoice are not taken off.",
                               "Solo facturas sin cobrar. No se restan créditos ni pagos aún sin aplicar."),
    "note.payables_basis": ("Unpaid bills only. Supplier credits not yet applied to a bill are not taken off.",
                            "Solo facturas sin pagar. No se restan créditos de proveedores aún sin aplicar."),
    "note.stock_basis": ("Quantities as QuickBooks has them now.", "Cantidades según QuickBooks en este momento."),
    "note.movement_basis": ("Units invoiced in the last 30 full days, which is not the same as units shipped. Returns are not taken off.",
                            "Unidades facturadas en los últimos 30 días completos, que no es lo mismo que enviadas. No se restan devoluciones."),
    "note.value_basis": ("An estimate: quantity on hand times today's purchase cost. Your accountant's figure can differ.",
                         "Es una estimación: cantidad disponible por el costo de compra de hoy. La cifra de su contador puede ser distinta."),
    "note.items_without_value": ("Products without a cost, or with stock below zero, are not in the value: {n}",
                                 "Productos sin costo, o con existencias bajo cero, no están en el valor: {n}"),
    # words in downloaded files
    "file.source": ("From QuickBooks, read", "De QuickBooks, leído"),
    "file.period": ("Period", "Período"), "file.currency": ("Currency", "Moneda"), "file.total": ("Total", "Total"),
    "file.own": ("Only the customers assigned to this sales rep", "Solo los clientes asignados a este vendedor"),
    "file.check": ("Not reconciled with the accounting books", "Sin conciliar con los libros contables"),
    "file.about": ("About", "Acerca de"),
}

LABELS = {lang: {key: pair[index] for key, pair in _ALL.items()} for index, lang in enumerate(("en", "es"))}
