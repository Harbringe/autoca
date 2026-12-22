import { useState } from 'react'
import { get, post, type Business } from './api'
import { Form, Page, Panel, Problem, useLoad, useRun } from './ui'

export function Settings() {
  const { data, error, again } = useLoad(() => get<{ business: Business; gst_percent: number }>('/admin-api/business'), 'business')
  const [saved, setSaved] = useState(false)
  const { problem, run } = useRun(again)
  const b = data?.business
  return (
    <Page title="Settings" about="Who your invoices are from. Invoices already issued keep the details they were issued with.">
      <Problem message={problem || error} />
      {b && (
        <Panel title="Your business">
          <Form
            key={JSON.stringify(b)}
            submit="Save details"
            about={b.gstin ? `Invoices are tax invoices with ${data.gst_percent}% GST: CGST and SGST within your state, IGST outside it.` : 'With no GSTIN, invoices go out without GST. Add it here once you are registered.'}
            fields={[
              { name: 'legal_name', label: 'Legal name', value: b.legal_name, required: true },
              { name: 'gstin', label: 'GSTIN', value: b.gstin },
              { name: 'sac', label: 'SAC code', value: b.sac },
              { name: 'email', label: 'Email on the invoice', type: 'email', value: b.email },
              { name: 'due_days', label: 'Days to pay', type: 'number', value: b.due_days },
              { name: 'usd_rate', label: 'Rupees to a dollar, until a bill says', value: b.usd_rate },
              { name: 'address', label: 'Address', type: 'area', value: b.address },
            ]}
            onSubmit={async (v) => setSaved(await run(() => post('/admin-api/business', v)))}
          />
          {saved && <p role="status" className="muted">Details saved.</p>}
        </Panel>
      )}
    </Page>
  )
}
