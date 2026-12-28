import styles from "./outputPdf.module.scss";

export const PDF_FILE_NAME = "workflow-output.pdf";

const A4_WIDTH_PT = 595.28;
const A4_HEIGHT_PT = 841.89;
const MARGIN_PT = 36;
const JPEG_QUALITY = 0.92;
const MAX_RENDER_SCALE = 2;
// Browsers refuse canvases much larger than this; a very long output is drawn a little coarser.
const MAX_CANVAS_PIXELS = 16_000_000;
// A page break is only taken at a block's edge if the page is at least this full by then.
const MIN_PAGE_FILL = 0.4;
// Edges between blocks where a page can end without cutting a line of text in two. Headings are
// left out so one never ends a page cut off from what it introduces.
// Text can be drawn slightly lower than it is laid out, so a page ends this far below a block's
// edge to take the whole last line with it.
const TEXT_DRAW_OFFSET_PX = 4;
const BREAKABLE_BLOCKS = "p, li, tbody tr, pre, blockquote, hr, figure, ul, ol, table";

export interface PageSlice {
  /** Offsets into the sheet, in CSS pixels. */
  top: number;
  bottom: number;
}

/**
 * Splits a sheet `totalHeight` tall into pages `pageHeight` tall. A page ends at the last of
 * `breakPoints` it can reach, so lines of text and table rows are not cut in two; where there is
 * none (one huge block), it ends where the page is full.
 */
export function planPages(
  totalHeight: number,
  pageHeight: number,
  breakPoints: readonly number[],
): PageSlice[] {
  const pages: PageSlice[] = [];
  let top = 0;
  while (top < totalHeight - 1) {
    const limit = top + pageHeight;
    const reachableBreaks = breakPoints.filter(
      (breakPoint) => breakPoint > top + pageHeight * MIN_PAGE_FILL && breakPoint <= limit,
    );
    const bottom =
      limit >= totalHeight
        ? totalHeight
        : reachableBreaks.length > 0
          ? Math.min(Math.max(...reachableBreaks), totalHeight)
          : limit;
    pages.push({ top, bottom });
    top = bottom;
  }
  return pages;
}

/**
 * Groups pages into runs no taller than `bandHeight`, each drawn as one picture: a long document
 * on a single canvas would be shrunk until unreadable, or refused by the browser.
 */
export function planBands(pages: readonly PageSlice[], bandHeight: number): PageSlice[][] {
  const bands: PageSlice[][] = [];
  for (const page of pages) {
    const band = bands.at(-1);
    if (band && page.bottom - band[0].top <= bandHeight) band.push(page);
    else bands.push([page]);
  }
  return bands;
}

/** A page may end between two lines of a code block, which can be far taller than a page. */
function codeLineEdges(sheet: HTMLElement, sheetTop: number): number[] {
  return Array.from(sheet.querySelectorAll("pre")).flatMap((block) => {
    const style = getComputedStyle(block);
    const lineHeight = Number.parseFloat(style.lineHeight);
    if (!(lineHeight > 1)) return [];
    const box = block.getBoundingClientRect();
    const top = box.top - sheetTop + (Number.parseFloat(style.paddingTop) || 0);
    const lines = Math.floor((box.bottom - sheetTop - top) / lineHeight);
    return Array.from(
      { length: lines },
      (_, line) => top + (line + 1) * lineHeight + TEXT_DRAW_OFFSET_PX,
    );
  });
}

/** A copy of what is shown, minus the controls that mean nothing on paper, laid out for paper. */
function buildSheet(content: HTMLElement): HTMLElement {
  const sheet = document.createElement("div");
  sheet.className = styles.sheet;
  const printable = content.cloneNode(true) as HTMLElement;
  printable.querySelectorAll("button, [role='status']").forEach((element) => element.remove());
  sheet.append(printable);
  document.body.append(sheet);
  return sheet;
}

/**
 * Where a page may end. The end of the output itself is left out: a page ending there would be
 * followed by one holding only the room under the last line.
 */
function findBreakPoints(sheet: HTMLElement): number[] {
  const sheetTop = sheet.getBoundingClientRect().top;
  const outputBottom = (sheet.lastElementChild ?? sheet).getBoundingClientRect().bottom - sheetTop;
  return Array.from(sheet.querySelectorAll(BREAKABLE_BLOCKS))
    .map((block) => block.getBoundingClientRect().bottom - sheetTop + TEXT_DRAW_OFFSET_PX)
    .concat(codeLineEdges(sheet, sheetTop))
    .filter((breakPoint) => breakPoint < outputBottom)
    .sort((first, second) => first - second);
}

let picturesBeingDrawn = 0;

/**
 * Runs `draw` with <body> marked so that text is measured in the right place (see the stylesheet).
 * The mark stays while any picture is still being drawn.
 */
async function whileDrawing<Picture>(draw: () => Promise<Picture>): Promise<Picture> {
  picturesBeingDrawn += 1;
  document.body.classList.add(styles.drawing);
  try {
    return await draw();
  } finally {
    picturesBeingDrawn -= 1;
    if (picturesBeingDrawn === 0) document.body.classList.remove(styles.drawing);
  }
}

/**
 * Makes a PDF of `content` as it looks on screen, so tables, code and headings keep the app's look
 * and any script the browser can show is drawn. The pages are pictures of the text rather than
 * text, which is why the PDF libraries are loaded only when one is asked for.
 */
export async function createOutputPdf(content: HTMLElement): Promise<Blob> {
  const [{ jsPDF }, { default: html2canvas }] = await Promise.all([
    import("jspdf"),
    import("html2canvas"),
  ]);
  const sheet = buildSheet(content);
  try {
    // Text drawn before its font arrives would be set in a fallback font.
    await document.fonts.ready;

    // A table too wide for the sheet widens it, and the page is scaled down, rather than cut off.
    if (sheet.scrollWidth > sheet.offsetWidth) sheet.style.width = `${sheet.scrollWidth}px`;
    const sheetWidth = sheet.offsetWidth;
    const sheetHeight = sheet.offsetHeight;
    const pointsPerPixel = (A4_WIDTH_PT - 2 * MARGIN_PT) / sheetWidth;
    const pageHeightPx = (A4_HEIGHT_PT - 2 * MARGIN_PT) / pointsPerPixel;
    const pages = planPages(sheetHeight, pageHeightPx, findBreakPoints(sheet));

    const bands = planBands(
      pages,
      MAX_CANVAS_PIXELS / (sheetWidth * MAX_RENDER_SCALE * MAX_RENDER_SCALE),
    );

    const pdf = new jsPDF({ unit: "pt", format: "a4" });
    let pageCount = 0;
    for (const band of bands) {
      const bandTop = band[0].top;
      const bandHeight = band[band.length - 1].bottom - bandTop;
      const scale = Math.min(
        MAX_RENDER_SCALE,
        Math.sqrt(MAX_CANVAS_PIXELS / (sheetWidth * bandHeight)),
      );
      const picture = await whileDrawing(() =>
        html2canvas(sheet, {
          scale,
          backgroundColor: "white",
          logging: false,
          ...(bands.length > 1 ? { y: bandTop, height: bandHeight } : {}),
        }),
      );
      const pixelsPerCssPixel = picture.width / sheetWidth;

      for (const page of band) {
        const slice = document.createElement("canvas");
        slice.width = picture.width;
        slice.height = Math.round((page.bottom - page.top) * pixelsPerCssPixel);
        slice
          .getContext("2d")
          ?.drawImage(
            picture,
            0,
            Math.round((page.top - bandTop) * pixelsPerCssPixel),
            slice.width,
            slice.height,
            0,
            0,
            slice.width,
            slice.height,
          );
        if (pageCount > 0) pdf.addPage();
        pageCount += 1;
        pdf.addImage(
          slice.toDataURL("image/jpeg", JPEG_QUALITY),
          "JPEG",
          MARGIN_PT,
          MARGIN_PT,
          A4_WIDTH_PT - 2 * MARGIN_PT,
          (page.bottom - page.top) * pointsPerPixel,
        );
      }
    }
    return pdf.output("blob");
  } finally {
    sheet.remove();
  }
}
