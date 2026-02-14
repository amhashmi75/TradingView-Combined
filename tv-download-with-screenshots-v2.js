const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const os = require("os");

const CHART_URL =
  process.argv[2] ||
  "https://www.tradingview.com/chart/sELQgjD0/?symbol=AMEX%3AKWEB";

// Extract symbol from URL for screenshot naming
function extractSymbol(url) {
  const match = url.match(/symbol=([^&]+)/i);
  if (match) {
    // Decode and clean up: "AMEX%3AKWEB" -> "KWEB"
    const decoded = decodeURIComponent(match[1]);
    return decoded.split(':').pop() || 'CHART';
  }
  return 'CHART';
}

const SYMBOL = extractSymbol(CHART_URL);

// Use the same profile directory as the working Python script
const PROFILE_DIR = process.env.TV_PROFILE_DIR || 
  path.join(os.homedir(), "AppData", "Local", "TradingView_Bot");
const OUTPUT_DIR = process.env.TV_OUTPUT_DIR || path.resolve("./downloads");
const SCREENSHOT_DIR = process.env.TV_SCREENSHOT_DIR || path.join(OUTPUT_DIR, "screenshots");
const HEADLESS = (process.env.HEADLESS || "0") === "1";
const SETUP = (process.env.TV_SETUP || "0") === "1";
const LAYOUT_NAME = process.env.TV_LAYOUT_NAME || "KWEB Regular";

// Control what actions to perform
const CAPTURE_SCREENSHOTS = (process.env.TV_SCREENSHOTS || "1") === "1";
const DOWNLOAD_DATA = (process.env.TV_DOWNLOAD || "1") === "1";

function ts() {
  return new Date().toISOString().replace(/[:.]/g, "-");
}

function tsForFilename() {
  // Match Python's datetime.now().strftime("%Y%m%d_%H%M%S") format
  const now = new Date();
  const yyyy = now.getFullYear();
  const mm = String(now.getMonth() + 1).padStart(2, '0');
  const dd = String(now.getDate()).padStart(2, '0');
  const hh = String(now.getHours()).padStart(2, '0');
  const min = String(now.getMinutes()).padStart(2, '0');
  const ss = String(now.getSeconds()).padStart(2, '0');
  return `${yyyy}${mm}${dd}_${hh}${min}${ss}`;
}

function escRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Retry an async function up to maxAttempts times with delayMs between attempts. */
async function retryAsync(fn, { maxAttempts = 3, delayMs = 2000 } = {}) {
  let lastError;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      return await fn();
    } catch (e) {
      lastError = e;
      console.log(`[${ts()}] Attempt ${attempt}/${maxAttempts} failed: ${e?.message || e}`);
      if (attempt < maxAttempts) {
        console.log(`[${ts()}] Retrying in ${delayMs}ms...`);
        await new Promise((r) => setTimeout(r, delayMs));
      }
    }
  }
  throw lastError;
}

function waitForEnter(msg) {
  console.log(msg);
  return new Promise((resolve) => {
    process.stdin.resume();
    process.stdin.once("data", () => resolve());
  });
}

async function clickTimeframe(page, timeframe) {
  console.log(`[${ts()}] Looking for timeframe button: ${timeframe}...`);

  const buttons = await page.locator('button').all();
  let clicked = false;
  
  for (const btn of buttons) {
    try {
      const text = await btn.textContent();
      if (text && text.trim() === timeframe) {
        const isVisible = await btn.isVisible();
        if (isVisible) {
          console.log(`[${ts()}] Found ${timeframe} button, clicking...`);
          await btn.click();
          clicked = true;
          break;
        }
      }
    } catch (e) {
      continue;
    }
  }
  
  if (!clicked) {
    const screenshotPath = path.join(OUTPUT_DIR, `debug-timeframe-${timeframe}-${ts()}.png`);
    fs.mkdirSync(OUTPUT_DIR, { recursive: true });
    await page.screenshot({ path: screenshotPath, fullPage: true });
    console.log(`[${ts()}] DEBUG: Screenshot saved to ${screenshotPath}`);
    throw new Error(`Could not find timeframe button: ${timeframe}`);
  }

  console.log(`[${ts()}] Waiting for chart to reload with ${timeframe} timeframe...`);
  await page.waitForTimeout(8000);
  console.log(`[${ts()}] Chart reloaded with ${timeframe} timeframe.`);
}

/**
 * Build a flexible locator for layout name: case-insensitive, allows extra/missing spaces.
 */
function layoutTextLocator(page, layoutName) {
  const normalized = layoutName.trim().replace(/\s+/g, " ").toLowerCase();
  const pattern = normalized.split(" ").map((w) => escRe(w)).join("\\s+");
  return page.locator(`text=/${pattern}/i`);
}

/**
 * Select a specific layout from the layouts dropdown.
 * Uses flexible matching (case-insensitive, flexible whitespace) and multiple ways to open the menu.
 */
async function selectLayout(page, layoutName) {
  console.log(`[${ts()}] Selecting layout: ${layoutName}...`);

  // Try 1: Look for dropdown arrows (same approach as download menu)
  const arrowElements = await page.locator('[class*="arrow-"]').all();
  console.log(`[${ts()}] Found ${arrowElements.length} elements with "arrow-" in class name`);

  let foundLayout = false;
  for (let i = 0; i < arrowElements.length; i++) {
    const arrow = arrowElements[i];
    const isVisible = await arrow.isVisible();

    if (!isVisible) {
      continue;
    }

    console.log(`[${ts()}] Trying arrow element ${i}...`);
    await arrow.click();
    await page.waitForTimeout(1500);

    // Match layout by flexible text (case-insensitive, flexible spaces)
    const flexibleLocator = layoutTextLocator(page, layoutName);
    const layoutElements = await flexibleLocator.all();
    console.log(`[${ts()}] After clicking arrow ${i}: found ${layoutElements.length} elements matching layout name`);

    for (const el of layoutElements) {
      try {
        if (!(await el.isVisible())) continue;
        const text = await el.textContent().catch(() => "");
        // Prefer clicking the element that has the layout name as its main text (not a tiny child)
        const box = await el.boundingBox().catch(() => null);
        if (!box || box.height < 10) continue;
        console.log(`[${ts()}] Clicking layout element: "${(text || "").trim().slice(0, 50)}"`);
        await el.click();
        foundLayout = true;
        break;
      } catch (e) {
        continue;
      }
    }

    if (foundLayout) {
      console.log(`[${ts()}] Layout "${layoutName}" selected.`);
      await page.waitForTimeout(5000);
      console.log(`[${ts()}] Layout loaded.`);
      return;
    }

    // This arrow didn't show the layout menu, close and try next
    console.log(`[${ts()}] Arrow ${i} didn't show the layout menu, trying next...`);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);
  }

  // Try 2: Look for a "Layout" button or tab that might open the layout list
  if (!foundLayout) {
    console.log(`[${ts()}] Trying "Layout" button / link...`);
    const layoutButtons = await page.getByText(/layout/i).all();
    for (let i = 0; i < Math.min(layoutButtons.length, 10); i++) {
      const btn = layoutButtons[i];
      try {
        if (!(await btn.isVisible())) continue;
        const text = (await btn.textContent()) || "";
        if (!/layout/i.test(text)) continue;
        await btn.click();
        await page.waitForTimeout(1500);
        const flexibleLocator = layoutTextLocator(page, layoutName);
        const layoutElements = await flexibleLocator.all();
        for (const el of layoutElements) {
          try {
            if (!(await el.isVisible())) continue;
            const box = await el.boundingBox().catch(() => null);
            if (!box || box.height < 10) continue;
            await el.click();
            foundLayout = true;
            break;
          } catch (e) {
            continue;
          }
        }
        if (foundLayout) {
          await page.waitForTimeout(5000);
          return;
        }
        await page.keyboard.press("Escape");
        await page.waitForTimeout(500);
      } catch (e) {
        continue;
      }
    }
  }

  if (!foundLayout) {
    const screenshotPath = path.join(OUTPUT_DIR, `debug-layout-${ts()}.png`);
    fs.mkdirSync(OUTPUT_DIR, { recursive: true });
    await page.screenshot({ path: screenshotPath, fullPage: true });
    console.log(`[${ts()}] DEBUG: Screenshot saved to ${screenshotPath}`);
    // Log visible text that might be layout names (in a common menu class)
    try {
      const menuText = await page.locator('[class*="menu"], [class*="dropdown"], [class*="drawer"]').first().textContent().catch(() => null);
      if (menuText) console.log(`[${ts()}] DEBUG: Menu text snippet: ${menuText.slice(0, 200)}...`);
    } catch (e) {}
    throw new Error(`Could not find layout: ${layoutName}`);
  }
}

/**
 * Capture a screenshot of the current chart view
 * Based on the Python tradingview_bot.py logic
 */
async function captureScreenshot(page, timeframe) {
  console.log(`[${ts()}] Capturing screenshot for ${timeframe}...`);
  
  try {
    // Ensure screenshot directory exists
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
    
    // Set viewport to consistent size (matching Python script)
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.waitForTimeout(1000);
    
    // Generate filename with symbol, timeframe, and timestamp
    const timestamp = tsForFilename();
    const filename = `${SYMBOL}_${timeframe}_${timestamp}.png`;
    const filepath = path.join(SCREENSHOT_DIR, filename);
    
    // Take screenshot of visible area (not full page, to match Python behavior)
    await page.screenshot({ path: filepath, fullPage: false });
    
    console.log(`[${ts()}] Screenshot saved: ${filename}`);
    await page.waitForTimeout(500);
    
    return filepath;
  } catch (e) {
    console.error(`[${ts()}] ERROR capturing screenshot for ${timeframe}:`, e?.message || e);
    return null;
  }
}

async function downloadChartData(page, timeframe) {
  console.log(`[${ts()}] Starting download process for ${timeframe}...`);

  // Close any open menu/dialog so we start from a clean state (helps on retries)
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);

  console.log(`[${ts()}] Looking for layouts dropdown arrow...`);

  const arrowElements = await page.locator('[class*="arrow-"]').all();
  console.log(`[${ts()}] Found ${arrowElements.length} elements with "arrow-" in class name`);

  let foundDownload = false;
  for (let i = 0; i < arrowElements.length; i++) {
    const arrow = arrowElements[i];
    const isVisible = await arrow.isVisible();

    if (!isVisible) {
      continue;
    }

    console.log(`[${ts()}] Trying arrow element ${i}...`);
    await arrow.click();
    await page.waitForTimeout(1000);

    const downloadElements = await page.locator('text=/Download.*chart.*data/i').all();
    console.log(`[${ts()}] After clicking arrow ${i}: found ${downloadElements.length} download elements`);

    if (downloadElements.length > 0) {
      const isDownloadVisible = await downloadElements[0].isVisible();
      if (isDownloadVisible) {
        console.log(`[${ts()}] Success! Arrow ${i} opened the menu with download option`);
        foundDownload = true;
        break;
      }
    }

    console.log(`[${ts()}] Arrow ${i} didn't open the download menu, trying next...`);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
  }

  if (!foundDownload) {
    throw new Error("Could not find arrow that opens the download menu");
  }

  console.log(`[${ts()}] Clicked dropdown arrow, waiting for menu...`);
  await page.waitForTimeout(2500);

  console.log(`[${ts()}] DEBUG: Checking for visible elements with 'download' text...`);
  const downloadElements = await page.locator('text=/download/i').all();
  console.log(`[${ts()}] DEBUG: Found ${downloadElements.length} elements with 'download' text`);

  for (let i = 0; i < Math.min(downloadElements.length, 5); i++) {
    try {
      const isVisible = await downloadElements[i].isVisible();
      if (isVisible) {
        const text = await downloadElements[i].textContent();
        console.log(`[${ts()}] DEBUG: Element ${i}: "${text?.trim()}"`);
      }
    } catch (e) {
      // ignore
    }
  }

  console.log(`[${ts()}] Looking for "Download chart data..." menu item...`);

  const menuItem = page.locator('text=/Download.*chart.*data/i').first();
  await menuItem.waitFor({ state: "visible", timeout: 15000 });
  console.log(`[${ts()}] Found "Download chart data..." menu item.`);

  console.log(`[${ts()}] Clicking "Download chart data…"`);
  await menuItem.click();

  console.log(`[${ts()}] Waiting for download dialog...`);
  await page.waitForTimeout(2500);

  console.log(`[${ts()}] Looking for time format dropdown...`);
  const timeFormatDropdown = page.locator('text="UNIX timestamp"').first();
  await timeFormatDropdown.waitFor({ state: "visible", timeout: 15000 });
  console.log(`[${ts()}] Found time format dropdown, clicking...`);
  await timeFormatDropdown.click();
  await page.waitForTimeout(500);

  console.log(`[${ts()}] Looking for ISO time option...`);
  const isoTimeOption = page.locator('text="ISO time"').first();
  await isoTimeOption.waitFor({ state: "visible", timeout: 15000 });
  console.log(`[${ts()}] Found ISO time option, clicking...`);
  await isoTimeOption.click();
  await page.waitForTimeout(500);

  console.log(`[${ts()}] Looking for Download button in dialog...`);
  const downloadButton = page.locator('button:has-text("Download")').first();
  await downloadButton.waitFor({ state: "visible", timeout: 15000 });
  console.log(`[${ts()}] Found Download button.`);

  const downloadWaiter = page.waitForEvent("download", { timeout: 60000 }).catch(() => null);

  console.log(`[${ts()}] Clicking Download button...`);
  await downloadButton.click();

  const download = await downloadWaiter;
  if (!download) {
    console.log(`[${ts()}] Warning: No download event detected, but continuing anyway...`);
    await page.waitForTimeout(3000);
    return;
  }

  fs.mkdirSync(OUTPUT_DIR, { recursive: true });
  const suggested = (download.suggestedFilename() || "chart-data.csv").replace(/[^\w.\-]+/g, "_");
  const outPath = path.join(OUTPUT_DIR, `${ts()}_${timeframe}_${suggested}`);
  await download.saveAs(outPath);

  console.log(`[${ts()}] Saved: ${outPath}`);
}

async function run(context) {
  console.log(`[${ts()}] Starting run function...`);
  console.log(`[${ts()}] Using profile directory: ${PROFILE_DIR}`);
  console.log(`[${ts()}] Symbol: ${SYMBOL}`);
  console.log(`[${ts()}] Layout: ${LAYOUT_NAME}`);
  console.log(`[${ts()}] Screenshots enabled: ${CAPTURE_SCREENSHOTS}`);
  console.log(`[${ts()}] Data download enabled: ${DOWNLOAD_DATA}`);
  
  let page = null;
  const pages = context.pages();
  if (pages.length > 0) {
    const testPage = pages[0];
    if (!testPage.isClosed()) {
      page = testPage;
      console.log(`[${ts()}] Using existing page.`);
    } else {
      console.log(`[${ts()}] Existing page was closed, creating new one.`);
    }
  }
  
  if (!page) {
    page = await context.newPage();
    console.log(`[${ts()}] Created new page.`);
  }

  console.log(`[${ts()}] Opening: ${CHART_URL}`);
  await page.goto(CHART_URL, { waitUntil: "load", timeout: 90000 });
  console.log(`[${ts()}] Page loaded.`);

  if (SETUP) {
    await waitForEnter(
      `\nSETUP MODE:\n- In the opened browser, log into TradingView and load the chart\n- Confirm the layout label text (currently expecting: "${LAYOUT_NAME}")\n- Then come back here and press ENTER to continue...\n`
    );
  }

  console.log(`[${ts()}] Waiting for chart to be ready...`);
  await page.waitForTimeout(5000);
  
  try {
    await page.locator("div.layout__area--top").first().waitFor({ state: "visible", timeout: 15000 });
    console.log(`[${ts()}] Chart element found.`);
  } catch (e) {
    console.log(`[${ts()}] Chart element not found, but continuing anyway...`);
  }

  console.log(`[${ts()}] Waiting for UI elements to fully render...`);
  await page.waitForTimeout(3000);

  // Close any open menu before selecting layout
  await page.keyboard.press("Escape");
  await page.waitForTimeout(500);

  // Select the specified layout before processing timeframes (with retries)
  console.log(`\n[${ts()}] ========== Selecting Layout ==========`);
  await retryAsync(() => selectLayout(page, LAYOUT_NAME), { maxAttempts: 3, delayMs: 2000 });
  console.log(`[${ts()}] ========== Layout Selected ==========\n`);

  const timeframes = ['3M', '1Y', '5Y'];
  
  console.log(`[${ts()}] Starting to process ${timeframes.length} timeframes: ${timeframes.join(', ')}`);

  const results = {
    screenshots: [],
    downloads: []
  };

  for (const timeframe of timeframes) {
    console.log(`\n[${ts()}] ========== Processing timeframe: ${timeframe} ==========`);

    try {
      // Close any open menu/dialog before each timeframe
      await page.keyboard.press("Escape");
      await page.waitForTimeout(500);

      // Step 1: Click the timeframe button (with retries)
      await retryAsync(() => clickTimeframe(page, timeframe), { maxAttempts: 2, delayMs: 2000 });

      // Step 2: Capture screenshot (if enabled)
      if (CAPTURE_SCREENSHOTS) {
        const screenshotPath = await captureScreenshot(page, timeframe);
        if (screenshotPath) {
          results.screenshots.push(screenshotPath);
        }
      }

      // Step 3: Download the chart data (if enabled, with retries)
      if (DOWNLOAD_DATA) {
        await retryAsync(() => downloadChartData(page, timeframe), { maxAttempts: 2, delayMs: 2000 });
        results.downloads.push(timeframe);
      }

      console.log(`[${ts()}] ========== Completed timeframe: ${timeframe} ==========\n`);
    } catch (e) {
      console.error(`[${ts()}] ERROR processing timeframe ${timeframe}:`, e?.message || e);
      throw e;
    }
  }

  console.log(`\n[${ts()}] ========== SUMMARY ==========`);
  console.log(`[${ts()}] Screenshots captured: ${results.screenshots.length}`);
  if (results.screenshots.length > 0) {
    console.log(`[${ts()}] Screenshot directory: ${SCREENSHOT_DIR}`);
  }
  console.log(`[${ts()}] Data files downloaded: ${results.downloads.length}`);
  if (results.downloads.length > 0) {
    console.log(`[${ts()}] Download directory: ${OUTPUT_DIR}`);
  }
  console.log(`[${ts()}] All operations completed successfully!`);
}

(async () => {
  console.log(`\n${"=".repeat(50)}`);
  console.log("  TradingView Automation (Screenshots + Data Download)");
  console.log("=".repeat(50));
  console.log(`Symbol: ${SYMBOL}`);
  console.log(`Layout: ${LAYOUT_NAME}`);
  console.log(`Timeframes: 3M, 1Y, 5Y`);
  console.log("=".repeat(50) + "\n");

  const context = await chromium.launchPersistentContext(PROFILE_DIR, {
    headless: HEADLESS,
    viewport: null,
    acceptDownloads: true,
  });

  try {
    await run(context);
    await context.close();
  } catch (e) {
    console.error("\nERROR:", e?.message || e);
    console.error("Keeping the browser open so you can inspect what's on screen.");
    await waitForEnter("Press ENTER to close the browser...");
    await context.close();
    process.exit(1);
  }
})();
