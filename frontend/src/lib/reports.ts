import type { ReportType } from '@/types'

export interface ReportInfo {
  type: ReportType
  title: string
  description: string
  // Shown in the index only to users whose work type uses it.
  flatRateOnly?: boolean
}

// The catalog lives here rather than behind an endpoint: titles and wording are
// the client's job (as with alerts), and each report has its own parameter form.
export const REPORTS: ReportInfo[] = [
  {
    type: 'summary',
    title: 'Riepilogo',
    description:
      'Un mese o un anno: entrate, uscite per categoria, risparmio e confronto con il piano 50/25/15/10. L’anno ha il dettaglio mese per mese.',
  },
  {
    type: 'net-worth',
    title: 'Patrimonio a una data',
    description:
      'Conti, investimenti, beni, crediti e debiti fiscali a una data scelta, con le quotazioni di quel giorno. Lo stesso calcolo del grafico storico.',
  },
  {
    type: 'flat-rate',
    title: 'P.IVA forfettaria',
    description:
      'L’anno fiscale per il commercialista: ricavi incassati, imponibile, imposta sostitutiva, INPS, bollo, fatture e F24.',
    flatRateOnly: true,
  },
  {
    type: 'transactions',
    title: 'Movimenti',
    description:
      'Estratto dei movimenti di un periodo, filtrabile per conto, categoria e tipo. Con un solo conto: saldo iniziale, progressivo e finale.',
  },
]

export function reportInfo(type: string | undefined): ReportInfo | undefined {
  return REPORTS.find((r) => r.type === type)
}
