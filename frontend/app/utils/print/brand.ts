import { escapeHtml } from './html'

/** Fixed wording explicitly approved by the owner (invoice.png, 2026-11-28). */
export const LETTERHEAD_ADDRESS = 'អាសយដ្ឋាន៖ ផ្ទះលេខ ១៦៨ ផ្លូវ ១១ បុរីពិភពថ្មី ផ្លូវជាតិលេខ ០៣ គម្រោង ០១ រាជធានីភ្នំពេញ\nAddress: #168, Street 11, New World Borey, National Road No. 03, Project 01, Phnom Penh'
export const LETTERHEAD_PHONE = 'Telephone No.: +855 081 99 25 15 / 096 20 21 233 / 068 99 25 15 / 099 99 25 15'
export const DOCUMENT_NOTES = [
  'សម្រាប់អតិថិជន តាមបណ្តាលខេត្ត/ក្រុង សុំធ្វើទូទាត់ជាមុន ទើបធ្វើជូន។',
  'ការទូទាត់ត្រូវកំណត់ក្នុងរយៈពេល 10 ថ្ងៃបន្ទាប់ពីថ្ងៃចេញវិក្កយបត្រ។',
  'សូមពិនិត្យមើលអោយបានត្រឹមត្រូវ មុនធ្វើការកក់ប្រាក់ ឬទូទាត់។',
  'ទំនិញទិញរួច មិនអាចប្តូរប្រាក់វិញបានទេ។',
  'អតិថិជនបញ្ជាក់ (ខ្នាត ទំហំ ចំនួន) អោយបានត្រូវ។',
] as const

export function buildDocumentNotesHtml(): string {
  return `<div class="document-notes"><p>ចំណាំ / Note</p><ul>${DOCUMENT_NOTES.map(note => `<li>${escapeHtml(note)}</li>`).join('')}</ul></div>`
}
