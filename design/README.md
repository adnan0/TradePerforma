# Design of the new website

Every screen of the new website, to look at and to build from. The website itself (Angular) is not built yet. The app still runs with the Streamlit pages in `views`.

## Look at it

Open `screens/Main.html` in a browser and click through the menu. The moon button at the bottom left changes between light and dark. The address can choose the look as well: `Main.html?theme=dark&frame=purple`.

| Page | Shows |
|---|---|
| `Main` | Overview of the session |
| `Welcome` | First visit, before a session exists |
| `Blotter`, `Trade`, `NewTrade` | All trades, the analysis of one trade beside them, and the entry of a trade with its FIX messages |
| `Import`, `ImportFix` | Import of a CSV or JSON file, and of FIX messages |
| `Performance`, `PnlCurve`, `Findings`, `Trades`, `DataAndMethod` | The five tabs of one analysis |
| `NewAnalysis` | The form that starts an analysis |
| `Assistant`, `Knowledge`, `Events` | Assistant, knowledge base, historical events |
| `PhoneOverview`, `PhoneBlotter`, `PhoneTrade`, `PhoneAssistant` | The same on a phone |
| `States` | Empty, loading, saved, wrong entry, before deleting, not available |
| `Foundations` | Colours, type sizes, and controls |

All trades and figures come from the demo files in `data/samples` and its free price sample.

## Rules

- **Colours.** Burgundy is the frame around the page. Purple marks everything that a person can act on, and the lines of the charts. Green and red are kept for gains and losses, amber for something to review.
- **Never by colour alone.** A gain has a plus sign, a loss a minus sign, and a finding an icon and a name.
- **One white sheet.** Thin lines divide it. No boxes inside boxes, no gradients, no decoration.
- **A dot on a line.** The logo is a line that ends in a dot. Every score and every cost is shown as a dot on its scale.
- **Text.** Hanken Grotesk, sentence case, nothing below 13 pixels, digits of the same width in tables.
- **Words.** Plain and professional, as in the current app. Findings describe trades, never the trader. Demo data always carries its label.
- **For everyone.** A visible focus, names for all icon buttons, enough contrast in light and dark, and touch areas of 44 pixels on a phone.

## Build from it

| File | Use in Angular |
|---|---|
| `tokens.css` | All colours as CSS variables, for light, dark, and the purple frame. They belong to `.tp`, the outermost element |
| `components.css` | All parts by class name: `.btn`, `.seg`, `.tabs`, `.t` (table), `.panel`, `.dialog`, `.range` (slippage and normal range), `.strip` (score) and others |
| `screens/*.html` | The markup of each screen. `screens/prototype.js` only makes it work in a browser |

The markup is close to an Angular template:

| In the pages | In Angular |
|---|---|
| `<tp-if when="view_all">` | `@if` |
| `<tp-for each="f" of="fields">` | `@for` |
| `onclick="{{ openRuns }}"` | `(click)` |
| `<tp-icon name="flag" size="17">` | An icon component. The drawings are in `prototype.js` |
| An `svg` with fixed numbers | A chart component that calculates them from the data |

The pages load the typeface from Google Fonts. The website must bring it along, so that it makes no request to another server.

## Only drawn so far

- These buttons do nothing in the pages: Previous, Next, the filters (Broker, Strategy, Execution, Source), Columns, Download, Choose another file, Paste messages, Show all, Read, Add a document, Rebuild the index, New conversation, Send, and the menu and tabs on a phone.
- The current app cannot do these yet: the question field at the top of a page (Ctrl K), questions to go on with below an answer, a chart inside an answer, and the data behind an answer as a list with names.
