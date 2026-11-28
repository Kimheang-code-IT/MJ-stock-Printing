<script setup lang="ts">
import type { DropdownMenuItem, TableColumn } from '@nuxt/ui'
import type { PaginationState } from '@tanstack/vue-table'
import { UBadge } from '#components'
import { h } from 'vue'
import type { AppRecord } from '~/config/admin-seed'
import { formatMoney } from '~/composables/module/useModule'
import { useSaleInvoicePrint } from '~/composables/common/useSaleInvoicePrint'
import { usePartyLedger } from '~/composables/party/usePartyLedger'
import { apiErrorMessage, isApiErrorHandled } from '~/utils/api/errors'
import { downloadTableExport } from '~/utils/export/table'
import { listTableRowMetaColumn, type TableRowMetaAction } from '~/utils/table/list-columns'
import type { ListTableSortOption } from '~/utils/table/list-table'
import { partyDay, type PartyHistory, type PartyKind } from '~/utils/party/ledger'

/**
 * Customer **Sales History** / Supplier **Purchase History** tab.
 * Reads the party-scoped history endpoints and shows backend totals only.
 */
const props = withDefaults(defineProps<{
  party?: AppRecord | null
  kind?: PartyKind
  reloadKey?: number
}>(), {
  party: null,
  kind: 'customer',
  reloadKey: 0,
})

const { t } = useI18n()
const auth = useAuthStore()
const preferences = usePreferencesStore()
const ledger = usePartyLedger()
const toast = useToast()
const { printSaleById } = useSaleInvoicePrint()

const canEdit = computed(() => props.kind === 'customer'
  ? auth.canAccessPage('pos.access')
  : auth.canAccessPage('stock.in'))

/** Sale rows can reprint their invoice (needs POS access for the receipt). */
const canPrintInvoice = computed(() => props.kind === 'customer' && auth.canAccessPage('pos.access'))

const rows = ref<PartyHistory[]>([])
const loading = ref(false)
const loadError = ref<string | null>(null)
const search = ref('')
const dateStart = ref('')
const dateEnd = ref('')
const statusFilter = ref('All')
const pagination = ref<PaginationState>({ pageIndex: 0, pageSize: 20 })

const partyId = computed(() => String(props.party?.id || ''))

async function load() {
  if (!partyId.value) {
    rows.value = []
    return
  }
  loading.value = true
  loadError.value = null
  try {
    rows.value = await ledger.listHistory(props.kind, partyId.value)
  }
  catch (error: unknown) {
    loadError.value = apiErrorMessage(error, t('api.somethingWentWrong'))
    rows.value = []
  }
  finally {
    loading.value = false
  }
}

watch(() => [partyId.value, props.kind, props.reloadKey] as const, () => void load(), { immediate: true })

/** Status filter options: every status present on the loaded rows + "All". */
const statusItems = computed(() => {
  const statuses = [...new Set(rows.value
    .map(row => String(row.status || '').trim())
    .filter(Boolean))]
    .sort((a, b) => a.localeCompare(b))
  return [
    { label: t('app.pos.allCategories'), value: 'All' },
    ...statuses.map(status => ({ label: status, value: status })),
  ]
})

function inDateRange(value: unknown): boolean {
  const day = partyDay(value)
  if (!day) return !dateStart.value && !dateEnd.value
  if (dateStart.value && day < dateStart.value) return false
  if (dateEnd.value && day > dateEnd.value) return false
  return true
}

const filteredRows = computed(() => {
  const needle = search.value.trim().toLowerCase()
  return rows.value
    .filter(row => statusFilter.value === 'All' || String(row.status || '') === statusFilter.value)
    .filter(row => inDateRange(row.date))
    .filter((row) => {
      if (!needle) return true
      return [row.documentNo, row.status]
        .map(value => String(value ?? '').toLowerCase())
        .some(value => value.includes(needle))
    })
})

function money(value: unknown, currency = preferences.currency) {
  return formatMoney(value, currency)
}

const columns = computed<TableColumn<PartyHistory & Record<string, unknown>>[]>(() => {
  const supplier = props.kind === 'supplier'
  const base: TableColumn<PartyHistory & Record<string, unknown>>[] = [
    {
      accessorKey: 'documentNo',
      header: supplier ? t('app.reports.purchaseNo') : t('app.fields.invoiceNo'),
      enableSorting: false,
      cell: ({ row }) => h('span', { class: 'font-medium whitespace-nowrap' }, row.original.documentNo || '—') as never,
    },
    {
      accessorKey: 'date',
      header: t('app.fields.date'),
      enableSorting: false,
      cell: ({ row }) => h('span', { class: 'text-muted whitespace-nowrap' }, partyDay(row.original.date) || '—') as never,
    },
    {
      accessorKey: 'total',
      header: t('app.fields.total'),
      enableSorting: false,
      meta: { class: { td: 'text-end tabular-nums', th: 'text-end' } },
      cell: ({ row }) => h('span', {}, money(row.original.total, row.original.currency)) as never,
    },
  ]
  if (!supplier) {
    base.push(
      {
        accessorKey: 'paidAmount',
        header: t('app.reports.paidAmount'),
        enableSorting: false,
        meta: { class: { td: 'text-end tabular-nums', th: 'text-end' } },
        cell: ({ row }) => h('span', {}, money(row.original.paidAmount, row.original.currency)) as never,
      },
      {
        accessorKey: 'debtAmount',
        header: t('app.reports.remainingAmount'),
        enableSorting: false,
        meta: { class: { td: 'text-end tabular-nums font-medium', th: 'text-end' } },
        cell: ({ row }) => h('span', {}, money(row.original.debtAmount, row.original.currency)) as never,
      },
    )
  }
  base.push({
    accessorKey: 'status',
    header: t('app.fields.status'),
    enableSorting: false,
    cell: ({ row }) => h(UBadge, { color: 'neutral', variant: 'subtle', size: 'sm' }, () => row.original.status || '—') as never,
  })
  if (canEdit.value || canPrintInvoice.value) {
    base.push(listTableRowMetaColumn<PartyHistory & Record<string, unknown>>({
      summary: '',
      items: row => editMenu(row as PartyHistory),
      actions: row => rowPrintActions(row as PartyHistory),
    }))
  }
  return base
})

/** Direct Print-invoice button on customer sale rows. */
function rowPrintActions(row: PartyHistory): TableRowMetaAction[] {
  if (!canPrintInvoice.value || !row.id) return []
  return [{
    icon: 'i-lucide-printer',
    label: t('app.pos.printInvoice'),
    onClick: () => { void printSaleById(row.id) },
  }]
}

const sortOptions = computed<ListTableSortOption[]>(() => [
  { key: 'date', kind: 'date', label: t('app.fields.date') },
  {
    key: 'documentNo',
    kind: 'number',
    label: props.kind === 'supplier' ? t('app.reports.purchaseNo') : t('app.fields.invoiceNo'),
  },
])

/** Bilingual statement export (docs/06): renders the CURRENT filtered
 *  history rows server-side to PDF or Excel, date-range in the subtitle. */
const exporting = ref(false)
async function exportStatement(format: 'pdf' | 'xlsx') {
  if (exporting.value) return
  exporting.value = true
  try {
    const kindLabel = props.kind === 'supplier' ? 'Supplier' : 'Customer'
    await downloadTableExport({
      title: `${kindLabel} Statement`,
      subtitle: props.party
        ? `${props.party.name ?? ''} — ${dateStart.value || '…'} → ${dateEnd.value || '…'}`.trim()
        : null,
      format,
      columns: props.kind === 'customer'
        ? [
            { key: 'documentNo', label: 'Invoice No.' },
            { key: 'date', label: 'Date', type: 'date' },
            { key: 'currency', label: 'Currency' },
            { key: 'total', label: 'Total', type: 'money' },
            { key: 'paidAmount', label: 'Paid', type: 'money' },
            { key: 'debtAmount', label: 'Remaining', type: 'money' },
            { key: 'status', label: 'Status' },
          ]
        : [
            { key: 'documentNo', label: 'Purchase No.' },
            { key: 'date', label: 'Date', type: 'date' },
            { key: 'currency', label: 'Currency' },
            { key: 'total', label: 'Total', type: 'money' },
            { key: 'status', label: 'Status' },
          ],
      rows: filteredRows.value as unknown as Array<Record<string, unknown>>,
    })
    toast.add({ title: t('core.exportDialog.exported', { n: filteredRows.value.length }), color: 'success' })
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: t('core.exportDialog.exportFailed'),
        description: apiErrorMessage(error, t('core.exportDialog.exportFailed')),
        color: 'error',
      })
    }
  }
  finally {
    exporting.value = false
  }
}

/** Edit reuses the original transaction screen (POS / Purchase) with the
 *  invoice loaded; saving reverse-applies the document. Return loads the same
 *  screen in return mode, which reverse-applies stock via the backend. */
function editMenu(row: PartyHistory): DropdownMenuItem[][] {
  if (!canEdit.value || !row.id) return []
  const customer = props.kind === 'customer'
  const documentNo = encodeURIComponent(row.documentNo)
  const items: DropdownMenuItem[] = [{
    label: t('app.reports.edit'),
    icon: 'i-lucide-pencil',
    onSelect: () => {
      void navigateTo(customer
        ? `/pos?editSaleId=${encodeURIComponent(row.id)}`
        : `/inventory/purchases/new?editPurchaseId=${encodeURIComponent(row.id)}&purchaseNo=${documentNo}`)
    },
  }]
  if (row.returnable) {
    items.push({
      label: t('app.reports.returnAll'),
      icon: 'i-lucide-undo-2',
      onSelect: () => {
        void navigateTo(customer
          ? `/pos?returnSaleId=${encodeURIComponent(row.id)}`
          : `/inventory/purchases/new?returnPurchaseId=${encodeURIComponent(row.id)}&purchaseNo=${documentNo}`)
      },
    })
  }
  return [items]
}
</script>

<template>
  <!-- Fit the viewport so the table fills the height and only the rows scroll
       (sticky header + footer); viewport units keep it responsive on all
       devices. Mirrors the shared BatchListPanel / QtyHistoryDialog pattern. -->
  <div class="flex h-[60vh] max-h-[70vh] min-h-[55vh] min-w-0 flex-col overflow-hidden">
    <div class="flex items-center justify-end gap-2 px-3 pt-2">
      <ReportsExportCenter :party-id="partyId" :party-kind="kind" :party-name="String(party?.name || '')" />
      <UButton
        size="sm"
        variant="soft"
        color="neutral"
        icon="i-lucide-file-spreadsheet"
        :loading="exporting"
        :aria-label="t('core.exportDialog.title')"
        @click="exportStatement('xlsx')"
      >
        Excel
      </UButton>
      <UButton
        size="sm"
        variant="soft"
        color="primary"
        icon="i-lucide-file-text"
        :loading="exporting"
        :aria-label="t('core.exportDialog.title')"
        @click="exportStatement('pdf')"
      >
        PDF
      </UButton>
    </div>
    <p v-if="loadError" class="px-3 pt-2 text-sm text-error">{{ loadError }}</p>
    <TableAppListTable
      v-model:search="search"
      v-model:pagination="pagination"
      v-model:date-start="dateStart"
      v-model:date-end="dateEnd"
      :data="filteredRows"
      :columns="columns"
      :loading="loading"
      show-date-range
      :sort-options="sortOptions"
      :date-label="t('app.fields.date')"
      :filters-active="statusFilter !== 'All'"
      :empty-title="t('app.ui.noRecords')"
    >
      <template #filters>
        <USelect
          v-model="statusFilter"
          :items="statusItems"
          value-key="value"
          size="sm"
          class="w-36"
          :aria-label="t('app.fields.status')"
        />
      </template>
    </TableAppListTable>
  </div>
</template>
