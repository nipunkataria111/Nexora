import { afterEach, describe, expect, it, vi } from "vitest";
import { createOutputPdf, planBands, planPages } from "./outputPdf";
import styles from "./outputPdf.module.scss";

const pdfDocument = vi.hoisted(() => ({
  addPage: vi.fn(),
  addImage: vi.fn(),
  output: vi.fn(() => new Blob(["%PDF"], { type: "application/pdf" })),
}));
const renderToCanvas = vi.hoisted(() => vi.fn());

vi.mock("jspdf", () => ({
  jsPDF: vi.fn(function () {
    return pdfDocument;
  }),
}));
vi.mock("html2canvas", () => ({ default: renderToCanvas }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.replaceChildren();
  Reflect.deleteProperty(HTMLElement.prototype, "offsetWidth");
  Reflect.deleteProperty(HTMLElement.prototype, "offsetHeight");
});

describe("planPages", () => {
  it("keeps a short output on one page", () => {
    expect(planPages(400, 1000, [100, 400])).toEqual([{ top: 0, bottom: 400 }]);
  });

  it("ends each page at the last block edge that fits, so no line is cut in two", () => {
    const pages = planPages(2500, 1000, [300, 700, 950, 1400, 1900, 2500]);

    expect(pages).toEqual([
      { top: 0, bottom: 950 },
      { top: 950, bottom: 1900 },
      { top: 1900, bottom: 2500 },
    ]);
  });

  it("ends a page where it is full when one block is taller than a page", () => {
    expect(planPages(2500, 1000, [2500])).toEqual([
      { top: 0, bottom: 1000 },
      { top: 1000, bottom: 2000 },
      { top: 2000, bottom: 2500 },
    ]);
  });

  it("does not leave a page nearly empty just to reach an edge", () => {
    // The only edge before the page is full is at 100: far too early to be worth a page.
    expect(planPages(1500, 1000, [100, 1500])[0]).toEqual({ top: 0, bottom: 1000 });
  });

  it("makes no pages for nothing", () => {
    expect(planPages(0, 1000, [])).toEqual([]);
  });
});

describe("planBands", () => {
  it("draws a long document in several pictures without cutting a page", () => {
    const pages = [0, 1, 2, 3, 4].map((page) => ({ top: page * 1000, bottom: (page + 1) * 1000 }));

    expect(planBands(pages, 2000).map((band) => band.length)).toEqual([2, 2, 1]);
    expect(planBands(pages, 500).map((band) => band.length)).toEqual([1, 1, 1, 1, 1]);
  });
});

describe("createOutputPdf", () => {
  function stubDrawing() {
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage,
    } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/jpeg;base64,AA");
    renderToCanvas.mockImplementation(() => {
      const picture = document.createElement("canvas");
      picture.width = 1440;
      picture.height = 600;
      return Promise.resolve(picture);
    });
    Object.defineProperty(document, "fonts", {
      value: { ready: Promise.resolve() },
      configurable: true,
    });
    // jsdom does no layout: the sheet is 720px wide and 1500px tall, which is two pages.
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
      configurable: true,
      get: () => 720,
    });
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
      configurable: true,
      get: () => 1500,
    });
    return { drawImage };
  }

  function buildContent() {
    const content = document.createElement("div");
    content.innerHTML =
      "<h3>Report</h3><p>Findings</p><button>Copy</button><span role='status'>Copied</span>";
    return content;
  }

  it("draws the output without its controls and returns a PDF", async () => {
    stubDrawing();
    let drawnText = "";
    renderToCanvas.mockImplementationOnce((sheet: HTMLElement) => {
      drawnText = sheet.innerHTML;
      return Promise.resolve(
        Object.assign(document.createElement("canvas"), { width: 1440, height: 600 }),
      );
    });

    const pdf = await createOutputPdf(buildContent());

    expect(pdf.type).toBe("application/pdf");
    expect(drawnText).toContain("Findings");
    expect(drawnText).not.toContain("<button");
    expect(drawnText).not.toContain("Copied");
    expect(pdfDocument.addImage).toHaveBeenCalledTimes(2);
    expect(pdfDocument.addPage).toHaveBeenCalledTimes(1);
  });

  it("keeps the text measure right only while the picture is drawn, so no line is cut off", async () => {
    stubDrawing();
    let isMarkedWhileDrawing = false;
    renderToCanvas.mockImplementationOnce(() => {
      isMarkedWhileDrawing = document.body.classList.contains(styles.drawing);
      return Promise.resolve(
        Object.assign(document.createElement("canvas"), { width: 1440, height: 600 }),
      );
    });

    await createOutputPdf(buildContent());

    expect(styles.drawing).toBeTruthy();
    expect(isMarkedWhileDrawing).toBe(true);
    expect(document.body.classList.contains(styles.drawing)).toBe(false);
  });

  it("keeps the text measure right for a PDF still being drawn when another one finishes", async () => {
    stubDrawing();
    const finishDrawing: (() => void)[] = [];
    renderToCanvas.mockImplementation(
      () =>
        new Promise((resolve) => {
          finishDrawing.push(() =>
            resolve(Object.assign(document.createElement("canvas"), { width: 1440, height: 600 })),
          );
        }),
    );

    const firstPdf = createOutputPdf(buildContent());
    await vi.waitFor(() => expect(finishDrawing).toHaveLength(1));
    const secondPdf = createOutputPdf(buildContent());
    await vi.waitFor(() => expect(finishDrawing).toHaveLength(2));
    finishDrawing[0]();
    await firstPdf;

    expect(document.body.classList.contains(styles.drawing)).toBe(true);
    finishDrawing[1]();
    await secondPdf;
    expect(document.body.classList.contains(styles.drawing)).toBe(false);
  });

  it("never adds a page for just the room under the last line", async () => {
    stubDrawing();
    // A page holds about 1059px of the sheet. The output ends at 1052px, and the room under it
    // takes the sheet to 1068px, just over a page.
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
      configurable: true,
      get: () => 1068,
    });
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (
      this: Element,
    ) {
      const bottom = this.tagName === "H3" ? 40 : this.id === "earlier" ? 900 : 1052;
      return { top: 0, bottom: this.className === styles.sheet ? 1068 : bottom } as DOMRect;
    });
    const content = document.createElement("div");
    content.innerHTML = "<h3>Report</h3><p id='earlier'>Findings</p><p>Last line</p>";

    await createOutputPdf(content);

    // The second page starts after the earlier block, so it carries the last line.
    const pageHeights = pdfDocument.addImage.mock.calls.map((call) => call[5] as number);
    expect(pageHeights).toHaveLength(2);
    expect(pageHeights[1]).toBeGreaterThan(pageHeights[0] / 10);
  });

  it("leaves nothing behind in the page once the PDF is made", async () => {
    stubDrawing();

    await createOutputPdf(buildContent());

    expect(document.body.children).toHaveLength(0);
  });

  it("cleans up and reports the failure when the page cannot be drawn", async () => {
    stubDrawing();
    renderToCanvas.mockRejectedValue(new Error("canvas too large"));

    await expect(createOutputPdf(buildContent())).rejects.toThrow("canvas too large");
    expect(document.body.children).toHaveLength(0);
  });
});
