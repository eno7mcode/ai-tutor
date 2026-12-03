/*
 * "Download PDF": builds a real PDF file in the browser and saves it straight away (no print screen).
 *
 * Needs two small libraries, installed once on your PC:   npm install jspdf html2canvas
 * They are loaded only when someone taps Download PDF, so the app itself stays as fast as before.
 *
 * How it works: the lesson is drawn into a hidden, white A4-width page, each section is photographed with
 * html2canvas, and the pictures are placed on A4 pages with jsPDF. Page breaks are chosen between paragraphs,
 * never through a line of text. If anything fails (very old phone, out of memory), the caller falls back
 * to the browser's print-to-PDF.
 */

const PAGE_CSS_WIDTH = 760 // px: the width the lesson is laid out at inside the PDF

function wait(ms) {
  return new Promise((r) => setTimeout(r, ms))
}

/** Offsets (px, from the top of `section`) where a page may break: the top of each block inside it. */
function breakPoints(section) {
  const top = section.getBoundingClientRect().top
  const points = new Set([0])
  section.querySelectorAll(':scope > *, :scope > * > li, :scope table tr').forEach((el) => {
    const y = Math.round(el.getBoundingClientRect().top - top)
    if (y > 0) points.add(y)
  })
  return [...points].sort((a, b) => a - b)
}

export async function downloadLessonPdf({ renderInto, fileName = 'StudyPilot-lesson.pdf', onProgress = () => {} }) {
  const [jspdfMod, h2cMod] = await Promise.all([import('jspdf'), import('html2canvas')])
  const JsPDF = jspdfMod.jsPDF || jspdfMod.default
  const html2canvas = h2cMod.default || h2cMod

  const host = document.createElement('div')
  host.className = 'pdf-export-host'
  host.style.cssText = `position:fixed;left:-20000px;top:0;width:${PAGE_CSS_WIDTH}px;background:#fff;z-index:-1;`
  document.body.appendChild(host)
  let cleanup = () => {}
  try {
    cleanup = (await renderInto(host)) || cleanup
    if (document.fonts && document.fonts.ready) await document.fonts.ready
    await wait(250)

    const pdf = new JsPDF({ unit: 'pt', format: 'a4', compress: true })
    const pageW = pdf.internal.pageSize.getWidth()
    const pageH = pdf.internal.pageSize.getHeight()
    const margin = 36
    const footer = 18
    const usableW = pageW - margin * 2
    const usableH = pageH - margin * 2 - footer
    const ptPerPx = usableW / PAGE_CSS_WIDTH
    // sharp text but sane memory: phones get a lighter setting (they run out of memory on huge pictures)
    const isPhone = Math.min(window.innerWidth, window.innerHeight) < 700
    const scale = isPhone ? 1.4 : Math.min(2, Math.max(1.2, window.devicePixelRatio || 1.5))

    // sections: the header block, then one block per lesson heading, then the references
    const sections = [...host.querySelectorAll('.pdf-block, .lesson-chunk')].filter((el) => el.offsetHeight > 0)
    let y = margin
    let first = true

    for (let i = 0; i < sections.length; i += 1) {
      onProgress(Math.round((i / sections.length) * 100))
      const section = sections[i]
      const heightPx = section.offsetHeight
      const canvas = await html2canvas(section, {
        scale,
        backgroundColor: '#ffffff',
        useCORS: true,
        logging: false,
        windowWidth: PAGE_CSS_WIDTH + 40,
      })
      const pxPerCanvas = canvas.height / heightPx // canvas pixels per css px
      const points = breakPoints(section)
      let start = 0 // css px already placed from this section

      // a new heading starts on a fresh page if less than ~6 lines are left
      if (!first && y > margin && pageH - margin - footer - y < 90) {
        pdf.addPage()
        y = margin
      }

      while (start < heightPx - 1) {
        const roomPx = (margin + usableH - y) / ptPerPx
        let end = Math.min(heightPx, start + roomPx)
        if (end < heightPx) {
          // break at the last block boundary that fits; if none fits, cut at the page edge
          const candidates = points.filter((p) => p > start + 20 && p <= end)
          if (candidates.length) end = candidates[candidates.length - 1]
          else if (y > margin) {
            pdf.addPage()
            y = margin
            continue
          }
        }
        const slice = document.createElement('canvas')
        slice.width = canvas.width
        slice.height = Math.max(1, Math.round((end - start) * pxPerCanvas))
        slice
          .getContext('2d')
          .drawImage(canvas, 0, Math.round(start * pxPerCanvas), canvas.width, slice.height, 0, 0, canvas.width, slice.height)
        const hPt = (end - start) * ptPerPx
        pdf.addImage(slice.toDataURL('image/jpeg', 0.85), 'JPEG', margin, y, usableW, hPt, undefined, 'FAST')
        y += hPt
        start = end
        if (start < heightPx - 1) {
          pdf.addPage()
          y = margin
        }
      }
      y += 8
      first = false
      await wait(0) // let the progress bar repaint
    }

    const pages = pdf.internal.getNumberOfPages()
    for (let p = 1; p <= pages; p += 1) {
      pdf.setPage(p)
      pdf.setFontSize(8)
      pdf.setTextColor(140)
      pdf.text(`StudyPilot  ·  page ${p} of ${pages}`, pageW / 2, pageH - margin / 2, { align: 'center' })
    }
    onProgress(100)
    pdf.save(fileName)
    return pages
  } finally {
    try {
      cleanup()
    } catch {
      /* ignore */
    }
    host.remove()
  }
}