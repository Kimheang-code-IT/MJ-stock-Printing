<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { h, type Component } from 'vue'
import { CommonAppInputDate, CommonAppMoneyField, UButton, UCheckbox, UDropdownMenu, UIcon, UInput, UInputMenu, UInputNumber, USelect } from '#components'
import type { ModuleLineColumn, ModuleTable } from '~/config/modules'
import { useModuleLabel } from '~/composables/module/useModule'
import { useAppDataStore } from '~/stores/app-data'
import type { DatePickerGranularity } from '~/utils/date-picker'
import { fileTableRowBy, fileTableRowCreated, fileTableRowName, filePreviewHref, revokeFilePreview, useFileAttachments } from '~/utils/module/attachments'
import { fileTypeIcon } from '~/utils/file-icon'
import { formatDate, formatDateTime, formatMoney, formatNumber } from '~/utils/format/format-service'
import { appTableUiCompactReadonly, appTableUiLine, appTableUiLineFit } from '~/utils/table/theme'
import { purchaseAreaM2, purchaseBilledQuantity } from '~/utils/stock/purchase-amounts'

const props = withDefaults(defineProps<{
  table: ModuleTable
  modelValue: Array<Record<string, unknown>>
  disabled?: boolean
  compact?: boolean
  viewOnlyActions?: boolean
  /** Hide the Add-row button (e.g. return-mode fixed line sets). */
  hideAdd?: boolean
  /** Hide the trailing row-actions menu (return-mode fixed line sets). */
  hideRowActions?: boolean
  /** Table-level validation message shown below the table (not a toast). */
  error?: string | null
  /** When set, renders a USD/KHR toggle beside the table title; it controls
   *  the currency every money amount on the document is entered in. */
  currency?: 'USD' | 'KHR'
}>(), {
  compact: false,
})

const emit = defineEmits<{
  'update:modelValue': [Array<Record<string, unknown>>]
  'update:currency': ['USD' | 'KHR']
  'rowAction': [action: 'view', row: Record<string, unknown>]
}>()

const { t, te } = useI18n()
const appData = useAppDataStore()

/** Select options sourced from a loaded entity collection (e.g. UOMs). */
function collectionSelectItems(collection: string): Array<{ label: string, value: string }> {
  return appData.list(collection).map((row) => {
    const code = String(row.code ?? '').trim()
    const symbol = String(row.symbol ?? '').trim()
    const name = String(row.name ?? '').trim()
    const label = [code && symbol ? `${code} (${symbol})` : (code || symbol), name]
      .filter(Boolean)
      .join(' — ')
    return { label: label || String(row.id), value: String(row.id) }
  })
}

const currencyOptions = [
  { value: 'USD' as const, symbol: '$', labelKey: 'app.pos.currencyUsd' },
  { value: 'KHR' as const, symbol: '៛', labelKey: 'app.pos.currencyKhr' },
]

function onCurrencySelect(value: 'USD' | 'KHR') {
  if (!props.disabled && value !== props.currency) emit('update:currency', value)
}
const { fieldLabel, tableTitle } = useModuleLabel()
const { inputRef, openPicker, rowsFromInput } = useFileAttachments()

function setFileInput(element: unknown) {
  inputRef.value = element as HTMLInputElement | null
}

const TableButton = UButton as Component
const TableCheckbox = UCheckbox as Component
const TableDate = CommonAppInputDate as Component
const TableIcon = UIcon as Component
const TableInput = UInput as Component
const TableInputMenu = UInputMenu as Component
const TableInputNumber = UInputNumber as Component
const TableInputCurrency = CommonAppMoneyField as Component
const TableMenu = UDropdownMenu as Component
const TableSelect = USelect as Component

const isFileTable = computed(() => props.table.kind === 'files' || props.table.key === 'attachments')
const cellSize = computed(() => props.compact ? 'xs' : 'sm')
const tableUi = computed(() => {
  if (props.table.fitWidth) return appTableUiLineFit
  return props.compact ? appTableUiCompactReadonly : appTableUiLine
})
/** fitWidth: table stretches to the page width (flex columns absorb the
 *  remainder); otherwise min-w-max keeps every input readable and scrolls. */
const tableClass = computed(() => [
  'app-table',
  props.compact ? 'app-table-compact' : '',
  props.table.fitWidth ? 'w-full' : 'min-w-max',
])

const moneyKeys = new Set(['unitPrice', 'unitAmount', 'taxPercent', 'taxAmount', 'lineTotal', 'total', 'amount'])
const numericKeys = new Set(['quantity', 'actualQuantity', 'remaining', 'height', 'width', 'areaM2', 'netWeightKg', 'grossWeightKg', 'weightKg', 'taxRate', ...moneyKeys])

function isEmptyCell(value: unknown): boolean {
  if (value === undefined || value === null || value === '') return true
  return typeof value === 'number' && value === 0
}

function columnCellClass(column: ModuleLineColumn, row?: Record<string, unknown>) {
  // Explicit per-column width override wins (schema opt-in).
  let base = 'min-w-28'
  if (column.width) base = column.width
  else if (column.key === 'blNo' || column.key === 'truckNo' || column.key === 'containerNo') base = 'w-36 min-w-28'
  else if (column.key === 'productId' || column.key === 'productName') base = 'w-72 min-w-56'
  else if (column.key === 'quantity' || column.key === 'actualQuantity' || column.key === 'remaining') base = 'w-20 min-w-20 text-right tabular-nums'
  else if (column.key === 'unit') base = 'w-24 min-w-24'
  else if (column.key === 'taxPercent' || column.key === 'taxRate') base = 'w-24 min-w-24 text-right tabular-nums'
  else if (column.key === 'netWeightKg' || column.key === 'grossWeightKg' || column.key === 'weightKg') {
    base = column.inlineFields?.length ? 'w-36 min-w-32 text-right tabular-nums' : 'w-28 min-w-24 text-right tabular-nums'
  }
  else if (moneyKeys.has(column.key)) base = column.inlineFields?.length ? 'w-44 min-w-40 text-right tabular-nums' : 'w-32 min-w-28 text-right tabular-nums'
  else if (column.key === 'containerRequirement' || column.key === 'containerRequirementId' || column.key === 'containerType' || column.key === 'feeType') base = 'w-36 min-w-28'
  else if (column.key === 'sealNo' || column.key === 'status') base = 'w-28 min-w-24'
  else if (column.key === 'placeRole') base = 'w-44 min-w-40'
  else if (column.key === 'place' || column.key === 'notes') base = 'min-w-40'
  else if (column.key === 'plannedActual') base = 'w-40 min-w-36'

  // Required cell left empty → inline red ring, only after a validation
  // attempt (the table-level `error` is set), so a fresh form stays clean.
  if (row && props.error && column.required && isEmptyCell(row[column.key])) {
    return `${base} ring-2 ring-inset ring-error bg-error/5`
  }
  return base
}

function displayValue(column: ModuleLineColumn, value: unknown, row?: Record<string, unknown>) {
  if (isFileTable.value && row) {
    if (column.key === 'fileName') return fileTableRowName(row) || '—'
    if (column.key === 'uploadedBy') return fileTableRowBy(row) || '—'
    if (column.key === 'uploadedAt') {
      const created = fileTableRowCreated(row)
      return created ? formatDateTime(created) : '—'
    }
  }
  if (value === undefined || value === null || value === '') return '—'
  // Area column: a plain count line has no area → show a dash, not "0".
  if (column.key === 'areaM2' && Number(value) === 0) return '—'
  if (column.type === 'number') {
    const number = Number(value)
    if (!Number.isFinite(number)) return String(value)
    if (moneyKeys.has(column.key)) {
      const currency = row?.currency ? String(row.currency) : props.currency
      if (column.key === 'total' && currency) return formatMoney(number, currency)
      return formatMoney(number, currency)
    }
    return formatNumber(number, { maximumFractionDigits: column.fractionDigits ?? 2, minimumFractionDigits: 0 })
  }
  if (column.type === 'date') return formatDate(value)
  if (column.type === 'datetime') return formatDateTime(value)
  return String(value)
}

function lineDateGranularity(column: ModuleLineColumn): DatePickerGranularity | null {
  if (column.type === 'datetime') return 'minute'
  if (column.type === 'date') return 'day'
  if (/At$|Time$/i.test(column.key)) return 'minute'
  if (/Date$/i.test(column.key)) return 'day'
  return null
}

function columnHeader(column: ModuleLineColumn) {
  return h('div', { class: numericKeys.has(column.key) ? 'text-right' : '' }, [
    h('span', fieldLabel(column)),
    column.required
      ? h('span', { class: 'ms-0.5 text-error', 'aria-hidden': 'true' }, '*')
      : null,
  ])
}

function inlineNumberFieldsCell(column: ModuleLineColumn, row: Record<string, unknown>, index: number) {
  const inlineFields = column.inlineFields || []
  const formatInlineNumber = (value: unknown) =>
    formatNumber(value, { maximumFractionDigits: 2, minimumFractionDigits: 0 })
  const summary = inlineFields
    .map(field => formatInlineNumber(row[field.key]))
    .join(' / ')
  const main = h('span', {
    class: [columnCellClass(column, row), 'block truncate tabular-nums text-xs'],
    title: summary,
  }, summary || '—')
  if (!inlineFields.length) return main
  if (props.disabled) return main
  return h('div', { class: 'space-y-0.5 text-right' }, [
    inlineFields.map(field =>
      h('div', { class: 'flex items-center justify-end gap-1' }, [
        h('span', { class: 'text-[11px] leading-none text-muted' }, fieldLabel(field)),
        h(TableInputNumber, {
          'modelValue': Number(row[field.key] || 0),
          'increment': false,
          'decrement': false,
          'size': cellSize.value,
          'class': 'w-20',
          'ui': { base: 'text-right tabular-nums' },
          'aria-label': fieldLabel(field),
          'onUpdate:modelValue': (value: number | null) => updateCell(index, field.key, value ?? 0),
        }),
      ]),
    ),
  ])
}

function inlineMoneyCell(column: ModuleLineColumn, row: Record<string, unknown>, index: number) {
  const inlineFields = column.inlineFields || []
  const main = h('span', {
    class: [columnCellClass(column, row), 'block truncate text-xs'],
    title: String(row[column.key] ?? ''),
  }, displayValue(column, row[column.key], row))
  if (!inlineFields.length) return main
  const formatInlineMoney = (value: unknown) => formatMoney(value)
  if (props.disabled) {
    const parts = inlineFields
      .map(field => ({ label: fieldLabel(field), value: Number(row[field.key] ?? 0) }))
      .filter(part => Number.isFinite(part.value) && part.value !== 0)
    if (!parts.length) return main
    return h('div', { class: 'space-y-0.5' }, [
      main,
      h('div', { class: 'space-y-0.5 text-right text-[11px] leading-tight text-muted tabular-nums' }, parts.map(part =>
        h('div', { title: `${part.label} ${formatInlineMoney(part.value)}` }, `${part.label} ${formatInlineMoney(part.value)}`),
      )),
    ])
  }
  return h('div', { class: 'space-y-0.5 text-right' }, [
    main,
    h('div', { class: 'space-y-0.5' }, inlineFields.map(field =>
      h('div', { class: 'flex items-center justify-end gap-1' }, [
        h('span', { class: 'text-[11px] leading-none text-muted' }, fieldLabel(field)),
        h(TableInputCurrency, {
          'modelValue': Number(row[field.key] || 0),
          'currency': String(row.currency || props.currency || ''),
          'inline': true,
          'size': cellSize.value,
          'class': 'w-20',
          'align': 'right',
          'aria-label': fieldLabel(field),
          'onUpdate:modelValue': (value: number | null) => updateCell(index, field.key, value ?? 0),
        }),
      ]),
    )),
  ])
}

const rows = computed({
  get: () => props.modelValue || [],
  set: value => emit('update:modelValue', value),
})

const tableRows = computed(() => rows.value.map((row, index) => ({ ...row, _rowIndex: index })))

function updateCell(index: number, key: string, value: unknown) {
  const next = rows.value.map((row, i) => i === index ? { ...row, [key]: value } : row)
  if (props.table.key === 'otherCharges') {
    const row = next[index]
    if (!row) return
    const qty = Number(row.quantity || 0)
    const selling = Number(row.sellingRate || 0)
    next[index] = { ...row, amount: qty * selling }
  }
  if (props.table.key === 'feeLines') {
    const row = next[index]
    if (!row) return
    const amount = Math.max(0, Number(row.quantity || 0) * Number(row.unitAmount || 0))
    next[index] = { ...row, amount: amount + Number(row.taxAmount || 0) }
  }
  if (props.table.key === 'pricingLines') {
    const row = next[index]
    if (!row) return
    const subtotal = Number(row.quantity || 0) * Number(row.unitPrice || 0)
    const tax = Number(row.taxAmount || 0)
    next[index] = { ...row, lineTotal: Number((subtotal + tax).toFixed(2)) }
  }
  if (props.table.key === 'lines') {
    const row = next[index]
    if (!row) return
    // Dimensional rows calculate area; purchases explicitly keep Qty manual.
    // Tables without dimensions retain their existing behavior.
    let line = row
    if ('height' in row || 'width' in row) {
      const height = Number(row.height || 0)
      const width = Number(row.width || 0)
      if (height > 0 && width > 0) {
        const area = purchaseAreaM2({ height, width }) ?? 0
        line = { ...row, areaM2: area, ...(props.table.quantityFromArea === false ? {} : { quantity: area }) }
      }
      else if (props.table.quantityFromArea === false) {
        line = { ...row, areaM2: 0 }
      }
    }
    const billed = props.table.priceByArea ? purchaseBilledQuantity(line) : Number(line.quantity || 0)
    const taxable = Math.max(0, billed * Number(line.unitAmount || 0))
    const tax = Number(line.taxAmount || line.tax || 0)
    next[index] = { ...line, amount: Number((taxable + tax).toFixed(2)) }
  }

  rows.value = next
}

function addRow() {
  if (isFileTable.value) {
    openPicker()
    return
  }
  const blank = Object.fromEntries(props.table.columns.map((column) => {
    if (column.type === 'number') return [column.key, 0]
    if (column.type === 'checkbox') return [column.key, String(column.options?.[1] ?? 'No')]
    if (column.type === 'select') {
      const items = typeof column.optionItems === 'function' ? [] : column.optionItems
      return [column.key, items?.[0]?.value || column.options?.[0] || '']
    }
    return [column.key, '']
  }))
  for (const column of props.table.columns) {
    for (const inline of column.inlineFields || []) {
      if (!(inline.key in blank)) blank[inline.key] = 0
    }
  }
  if (props.table.key === 'uomPrices') {
    blank.factorToBase = 1
    blank.salePrice = 0
    blank.isDefaultSale = 'false'
  }
  if (props.table.key === 'uomConversions') {
    blank.factor = 1
  }
  if (props.table.key === 'containerRequirements') {
    blank.quantity = 1
    blank.actualQuantity = 0
    blank.remaining = 1
  }
  if (props.table.key === 'actualContainers') {
    blank.status = 'Expected'
    blank.netWeightKg = 0
    blank.grossWeightKg = 0
    blank.containerNo = ''
  }
  if (props.table.key === 'places') {
    blank.placeRole = 'Pickup'
    blank.place = ''
    blank.plannedActual = ''
    blank.notes = ''
    blank.sequence = rows.value.length + 1
  }
  rows.value = [...rows.value, blank]
}

function onFilesChosen(event: Event) {
  const added = rowsFromInput(event)
  if (added.length) rows.value = [...rows.value, ...added]
}

function fileNameCell(row: Record<string, unknown>) {
  const name = fileTableRowName(row) || '—'
  const icon = fileTypeIcon({ name, mimeType: String(row.mimeType || '') })
  const href = name === '—' ? null : filePreviewHref(row)
  const labelClass = props.compact
    ? 'block min-w-0 truncate text-xs font-medium text-highlighted'
    : 'block min-w-0 truncate text-sm font-medium text-highlighted'
  const label = href
    ? h('a', {
      href,
      target: '_blank',
      rel: 'noopener noreferrer',
      class: [labelClass, 'hover:text-primary hover:underline'],
      title: name,
      'aria-label': t('app.ui.previewFile', { name }),
    }, name)
    : h('span', { class: labelClass, title: name }, name)
  return h('div', { class: 'flex min-w-0 items-center gap-1.5' }, [
    h(TableIcon, { name: icon.icon, class: ['size-4 shrink-0', icon.class] }),
    label,
  ])
}

function removeRow(index: number) {
  const row = rows.value[index]
  if (row) revokeFilePreview(row)
  rows.value = rows.value.filter((_, i) => i !== index)
}

const columns = computed<TableColumn<Record<string, unknown>>[]>(() => {
  const cols: TableColumn<Record<string, unknown>>[] = [
    {
      id: 'rowNumber',
      header: '#',
      meta: { class: { th: 'w-8', td: 'w-8' } },
      cell: ({ row }) => h('span', { class: props.compact ? 'text-[11px] tabular-nums text-muted' : 'text-xs tabular-nums text-muted' }, Number(row.original._rowIndex || 0) + 1),
      enableSorting: false,
    },
    ...props.table.columns.map(column => ({
      accessorKey: column.key,
      header: () => columnHeader(column),
      enableSorting: false,
      cell: ({ row }: { row: { original: Record<string, unknown> } }) => {
        const index = Number(row.original._rowIndex || 0)
        if (isFileTable.value && column.key === 'fileName') return fileNameCell(row.original)
        if (column.inlineFields?.length && !moneyKeys.has(column.key)) {
          return inlineNumberFieldsCell(column, row.original, index)
        }
        if (props.disabled || column.computed || isFileTable.value) {
          return inlineMoneyCell(column, row.original, index)
        }
        if (column.type === 'checkbox') {
          return h(TableCheckbox, {
            'modelValue': row.original[column.key],
            'trueValue': String(column.options?.[0] ?? 'Yes'),
            'falseValue': String(column.options?.[1] ?? 'No'),
            'disabled': props.disabled || column.computed,
            'size': cellSize.value,
            'aria-label': fieldLabel(column),
            'onUpdate:modelValue': (value: unknown) => updateCell(index, column.key, value),
          })
        }
        if (column.type === 'select') {
          // optionItems may be a per-row resolver (e.g. options from the row's product).
          const resolvedItems = typeof column.optionItems === 'function'
            ? column.optionItems(row.original)
            : column.optionItems
          const collectionItems = column.optionsCollection
            ? collectionSelectItems(column.optionsCollection)
            : []
          const items = collectionItems.length
            ? collectionItems
            : (resolvedItems?.length
                ? resolvedItems
                : (column.options || []).filter(Boolean).map(option => ({ label: option, value: option })))
          if (column.searchable) {
            // Searchable picker (e.g. product by name): UInputMenu with value-key.
            return h(TableInputMenu, {
              'modelValue': String(row.original[column.key] || '') || undefined,
              'items': items,
              'valueKey': 'value',
              'labelKey': 'label',
              'disabled': props.disabled || column.computed,
              'size': cellSize.value,
              'class': ['w-full', columnCellClass(column, row.original)],
              'onUpdate:modelValue': (value: unknown) => updateCell(index, column.key, value),
            })
          }
          return h(TableSelect, {
            'modelValue': String(row.original[column.key] || '') || undefined,
            'items': items,
            'disabled': props.disabled || column.computed,
            'size': cellSize.value,
            'class': ['w-full', columnCellClass(column)],
            'onUpdate:modelValue': (value: unknown) => updateCell(index, column.key, value),
          })
        }
        if (column.type === 'number') {
          const Input = moneyKeys.has(column.key) ? TableInputCurrency : TableInputNumber
          const inputProps: Record<string, unknown> = {
            'modelValue': Number(row.original[column.key] || 0),
            'disabled': props.disabled || column.computed,
            'size': cellSize.value,
            'class': ['w-full', columnCellClass(column)],
            'onUpdate:modelValue': (value: number | null) => updateCell(index, column.key, value ?? 0),
          }
          if (moneyKeys.has(column.key)) {
            inputProps.currency = String(row.original.currency || props.currency || '')
            inputProps.align = 'right'
            inputProps.inline = true
          }
          else {
            if (column.step != null) inputProps.step = column.step
            if (column.fractionDigits != null) inputProps.formatOptions = { maximumFractionDigits: column.fractionDigits }
            inputProps.increment = false
            inputProps.decrement = false
            inputProps.ui = { base: 'text-right tabular-nums' }
          }
          return h(Input, inputProps)
        }
        const dateGranularity = lineDateGranularity(column)
        if (dateGranularity) {
          return h(TableDate, {
            'modelValue': String(row.original[column.key] ?? ''),
            'granularity': dateGranularity,
            'disabled': props.disabled || column.computed,
            'size': cellSize.value,
            'class': `w-full ${columnCellClass(column, row.original)}`,
            'onUpdate:modelValue': (value: string) => updateCell(index, column.key, value),
          })
        }
        return h(TableInput, {
          'modelValue': String(row.original[column.key] ?? ''),
          'disabled': props.disabled || column.computed,
          'size': cellSize.value,
          'class': `w-full ${columnCellClass(column)}`,
          'onUpdate:modelValue': (value: string) => updateCell(index, column.key, value),
        })
      },
    })),
  ]
  if (!props.disabled && !props.hideRowActions) {
    cols.push({
      id: 'actions',
      header: () => h('span', { class: 'sr-only' }, t('common.actions')),
      meta: { class: { th: 'w-10', td: 'w-10' } },
      enableSorting: false,
      cell: ({ row }) => {
        const items: Array<Array<{ label: string, icon: string, color?: 'error', onSelect: () => void }>> = [[]]
        const actions = items[0]!
        if (isFileTable.value && filePreviewHref(row.original)) {
          actions.push({
            label: t('app.ui.preview'),
            icon: 'i-lucide-external-link',
            onSelect: () => {
              const href = filePreviewHref(row.original)
              if (href && import.meta.client) window.open(href, '_blank', 'noopener,noreferrer')
            },
          })
        }
        actions.push({
          label: t('actions.delete'),
          icon: 'i-lucide-trash-2',
          onSelect: () => removeRow(Number(row.original._rowIndex || 0)),
        })
        return h(TableMenu, {
          items,
        }, {
          default: () => h(TableButton, {
            icon: 'i-lucide-ellipsis',
            color: 'neutral',
            variant: 'ghost',
            size: 'xs',
            square: true,
            'aria-label': t('common.actions'),
          }),
        })
      },
    })
  }
  else if (props.viewOnlyActions) {
    cols.push({
      id: 'actions',
      header: () => h('span', { class: 'sr-only' }, t('common.actions')),
      meta: { class: { th: 'w-10', td: 'w-10' } },
      enableSorting: false,
      cell: ({ row }) => h(TableButton, {
        label: 'View',
        color: 'neutral',
        variant: 'ghost',
        size: 'xs',
        onClick: () => emit('rowAction', 'view', row.original),
      }),
    })
  }
  return cols
})
</script>

<template>
  <section :class="compact ? 'space-y-2' : 'space-y-3'">
    <div class="flex items-center justify-between gap-2">
      <h3 :class="compact ? 'text-xs font-medium text-highlighted' : 'text-sm font-medium text-highlighted'">
        {{ tableTitle(table) }}
      </h3>
      <div class="flex items-center gap-2">
        <UFieldGroup
          v-if="currency"
          size="xs"
        >
          <UButton
            v-for="option in currencyOptions"
            :key="option.value"
            :label="option.symbol"
            :color="currency === option.value ? 'primary' : 'neutral'"
            :variant="currency === option.value ? 'soft' : 'outline'"
            :disabled="disabled"
            :title="t(option.labelKey)"
            :aria-label="t(option.labelKey)"
            :aria-pressed="currency === option.value"
            @click="onCurrencySelect(option.value)"
          />
        </UFieldGroup>
        <UButton
v-if="!disabled && !hideAdd"
:size="compact ? 'xs' : 'sm'"
color="neutral"
variant="soft"
          :icon="isFileTable ? 'i-lucide-upload' : 'i-lucide-plus'"
          :label="table.addLabelKey && te(table.addLabelKey) ? t(table.addLabelKey) : (table.addLabel || t('app.ui.addRow'))"
          @click="addRow" />
      </div>
    </div>
    <input
v-if="isFileTable && !disabled"
:ref="setFileInput"
type="file"
multiple
class="hidden"
@change="onFilesChosen">
    <div class="overflow-x-auto">
      <UTable
:data="tableRows"
:columns="columns"
        :get-row-id="(row: Record<string, unknown>) => String(row._rowIndex ?? '')"
        :class="tableClass"
:ui="tableUi" />
    </div>
    <p v-if="error" class="text-sm text-error">{{ error }}</p>
  </section>
</template>

