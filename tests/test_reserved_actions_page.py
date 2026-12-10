import json
import os
from pathlib import Path

import pytest

from js_lift import NODE, JsSource, line_containing, run_node
from test_grid_highlight_escaping import browser  # noqa: F401 -- fixture

JS = Path(os.environ.get("MANAGER_JS_DIR") or (Path(__file__).resolve().parent.parent / "js"))
EXTENSION = "http://manager.test/extensions/comfyui-manager/"
CONTENT_TYPES = {".js": "text/javascript", ".css": "text/css"}
CANCEL = "/manager/reserved/cancel"

SCRIPTS = {
    "api.js": """
        class Api extends EventTarget {
            async getNodeDefs() { return {}; }
            async fetchApi(route, options) {
                const path = route.split('?')[0];
                const body = options?.body ? JSON.parse(options.body) : null;
                requested.push({path, method: options?.method ?? 'GET', body});
                let answer = server[path];
                let status = 200;
                if(typeof answer === 'function') [status, answer] = answer(body);
                if(answer === undefined) return {status: 404, statusText: 'Not Found', text: async () => ''};
                return {status, json: async () => structuredClone(answer), text: async () => String(answer)};
            }
        }
        export const api = new Api();
    """,
    "app.js": """
        const dialog = document.createElement('div');
        export const app = {
            graph: {_nodes: [], extra: {}},
            registerExtension() {},
            ui: {settings: {settingsValues: {}}, dialog: {element: dialog, show(html) {
                dialogs.push(html);
                dialog.innerHTML = html;
                document.body.append(dialog);
            }}},
        };
    """,
    "ui.js": """
        export function $el(tag, props, children) {
            if(Array.isArray(props)) [props, children] = [{}, props];
            const names = tag.split('.');
            const element = document.createElement(names.shift());
            element.classList.add(...names);
            const {parent, style, ...rest} = props ?? {};
            Object.assign(element.style, style);
            Object.assign(element, rest);
            element.append(...(children ?? []));
            parent?.append(element);
            return element;
        }
        export class ComfyDialog {}
    """,
}


def pack(key, state="not-installed", version="1.0.0", reserved=None):
    repository = "https://github.com/zz-example/" + key
    row = {"id": key, "title": key, "author": "zz-example", "description": "nodes", "repository": repository,
           "reference": repository, "files": [repository], "install_type": "cnr", "version": version,
           "cnr_latest": "1.2.0", "state": state, "stars": 10, "last_update": "2025-01-01 00:00:00"}
    if version == "unknown":
        row.pop("id")
    if reserved is not None:
        row["reserved"] = reserved
    return row


RESERVED = {
    "zz-fresh": {"kind": "install", "version": "1.2.0"},
    "zz-switch": {"kind": "install", "version": "1.2.0"},
    "zz-removed": {"kind": "uninstall", "version": None},
    "zz-updated": {"kind": "update", "version": None},
    "zz-git": {"kind": "disable", "version": None},
}
ROWS = [
    pack("zz-fresh", reserved=RESERVED["zz-fresh"]),
    pack("zz-switch", "enabled", reserved=RESERVED["zz-switch"]),
    pack("zz-removed", "enabled", reserved=RESERVED["zz-removed"]),
    pack("zz-updated", "enabled", reserved=RESERVED["zz-updated"]),
    pack("zz-git", "enabled", "unknown", reserved=RESERVED["zz-git"]),
    pack("zz-plain"),
]
APPLIED_AT = "2026-12-09T10:00:00+00:00"
FAILURE = {"zz-broken": {"kind": "install", "status": "error", "msg": "Install(git-clone) error: the clone failed"},
           "zz-fresh": {"kind": "install", "status": "success", "msg": ""},
           "zz-gone": {"kind": "uninstall", "status": "skip", "msg": "Not installed"}}


CANCEL_ROUTE = """(body) => {
    const map = server['/manager/reserved'].reserved;
    if(!(body.id in map)) return [404, 'No action is reserved'];
    delete map[body.id];
    for(const row of Object.values(server['/customnode/getlist'].node_packs)) {
        if((row.id ?? row.files[0].split('/').pop()) == body.id) delete row.reserved;
    }
    return [200, {reserved: map}];
}"""


def open_manager(page, rows=ROWS, reserved=RESERVED, last_result=None, last_applied_at=None):
    page.evaluate("""async ({module, rows, reserved, last_result, last_applied_at}) => {
        const CANCEL_ROUTE = %s;
        window.requested = [];
        window.dialogs = [];
        window.server = {
            '/customnode/getlist': {channel: 'default', node_packs: Object.fromEntries(rows.map(row => [row.id ?? row.files[0].split('/').pop(), row]))},
            '/customnode/getmappings': {},
            '/manager/queue/status': {total_count: 0, done_count: 0, in_progress_count: 0, is_processing: false},
            '/manager/reserved': {reserved, last_result, last_applied_at},
            '/manager/reserved/cancel': CANCEL_ROUTE,
        };
        const {app} = await import('/scripts/app.js');
        const {setManagerInstance} = await import(new URL('common.js', module).href);
        setManagerInstance({datasrc_combo: {value: 'cache'}});
        const {CustomNodesManager} = await import(module);
        CustomNodesManager.instance = new CustomNodesManager(app, null);
        CustomNodesManager.instance.show(CustomNodesManager.ShowMode.NORMAL);
    }""" % CANCEL_ROUTE, {"module": EXTENSION + "custom-nodes-manager.js", "rows": rows, "reserved": reserved,
           "last_result": last_result or {}, "last_applied_at": last_applied_at})
    page.wait_for_function("document.querySelector('.cn-manager-status').textContent == '%d custom nodes'" % len(rows))
    settle(page)


def settle(page):
    page.evaluate("async () => { for(let i = 0; i < 20; i++) await new Promise(resolve => setTimeout(resolve)); }")


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page(viewport={"width": 1600, "height": 2000})

    def route(request):
        url = request.request.url
        name = url.rsplit("/", 1)[-1]
        if url == "http://manager.test/":
            request.fulfill(body="<body></body>", content_type="text/html")
        elif url.startswith(EXTENSION) and (JS / name).is_file():
            request.fulfill(path=str(JS / name), content_type=CONTENT_TYPES.get((JS / name).suffix, "text/plain"))
        elif url == "http://manager.test/scripts/" + name and name in SCRIPTS:
            request.fulfill(body=SCRIPTS[name], content_type="text/javascript")
        else:
            request.abort()

    page.route("**/*", route)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.goto("http://manager.test/")
    yield page
    page.close()


def shown(page):
    return page.evaluate("""() => {
        const rows = [...document.querySelectorAll('.cn-manager-grid .tg-body .tg-row')];
        return {
            rows: Object.fromEntries(rows.filter(row => row.querySelector('.cn-pack-name')).map(row => {
                const right = rows.find(other => other.getAttribute('row') == row.getAttribute('row') && other != row);
                return [row.querySelector('.cn-pack-name').innerText.trim(), right.querySelector('.cn-install-buttons').innerText.trim()];
            })),
            restart: document.querySelector('.cn-manager-restart').checkVisibility(),
        };
    }""")


def row_button(page, title, mode):
    page.evaluate("""({title, mode}) => {
        const rows = [...document.querySelectorAll('.cn-manager-grid .tg-body .tg-row')];
        const row = rows.find(row => row.querySelector('.cn-pack-name')?.innerText.trim() == title);
        const right = rows.find(other => other.getAttribute('row') == row.getAttribute('row') && other != row);
        right.querySelector(`button[mode="${mode}"]`).click();
    }""", {"title": title, "mode": mode})
    settle(page)


def cancels(page):
    return [request["body"] for request in page.evaluate("requested") if request["path"] == CANCEL]


def test_the_rows_show_what_the_server_reserved_with_a_cancel_button(page):
    open_manager(page)

    assert shown(page) == {"rows": {
        "zz-fresh": "Install reserved\nCancel",
        "zz-switch": "Switch to 1.2.0 reserved\nCancel",
        "zz-removed": "Uninstall reserved\nCancel",
        "zz-updated": "Update reserved\nCancel",
        "zz-git": "Disable reserved\nCancel",
        "zz-plain": "Install",
    }, "restart": True}
    assert page.errors == []


def test_cancel_removes_the_reservation_and_the_row_gets_the_buttons_of_its_state(page):
    open_manager(page)

    row_button(page, "zz-switch", "cancel")
    row_button(page, "zz-git", "cancel")

    assert cancels(page) == [{"id": "zz-switch"}, {"id": "zz-git"}]
    rows = shown(page)["rows"]
    assert rows["zz-switch"] == "Try update\nSwitch Ver\nDisable\nUninstall"
    assert rows["zz-git"] == "Try update\nDisable\nUninstall"
    assert rows["zz-fresh"] == "Install reserved\nCancel"
    assert page.errors == []


def test_restart_is_offered_only_while_something_is_reserved(page):
    open_manager(page, rows=[ROWS[0], ROWS[-1]], reserved={"zz-fresh": RESERVED["zz-fresh"]})
    assert shown(page)["restart"] is True

    row_button(page, "zz-fresh", "cancel")

    assert shown(page) == {"rows": {"zz-fresh": "Install", "zz-plain": "Install"}, "restart": False}


def test_a_reservation_of_a_nodepack_that_is_not_in_the_list_offers_the_restart(page):
    open_manager(page, rows=[ROWS[-1]], reserved={"zz-cloned-by-url": {"kind": "install", "version": "unknown"}})

    assert shown(page) == {"rows": {"zz-plain": "Install"}, "restart": True}


def test_a_registry_id_with_capitals_is_shown_and_canceled_by_the_key_of_the_server(page):
    open_manager(page, rows=[pack("ComfyUI_Mixed", "enabled"), ROWS[-1]], reserved={"ComfyUI_Mixed": {"kind": "uninstall", "version": None}})
    assert shown(page)["rows"]["ComfyUI_Mixed"] == "Uninstall reserved\nCancel"

    row_button(page, "ComfyUI_Mixed", "cancel")

    assert cancels(page) == [{"id": "ComfyUI_Mixed"}]
    assert shown(page) == {"rows": {"ComfyUI_Mixed": "Try update\nSwitch Ver\nDisable\nUninstall", "zz-plain": "Install"}, "restart": False}
    assert page.errors == []


def test_a_reload_of_the_page_shows_the_reservations_again(page):
    open_manager(page)
    page.reload()

    open_manager(page)

    assert shown(page)["rows"]["zz-removed"] == "Uninstall reserved\nCancel"
    assert shown(page)["restart"] is True
    assert page.errors == []


def test_the_selection_bar_cancels_the_reservations_of_the_selected_rows(page):
    open_manager(page, rows=[ROWS[0], ROWS[2], ROWS[-1]], reserved={key: RESERVED[key] for key in ("zz-fresh", "zz-removed")})

    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    bar = page.locator(".cn-manager-selection .cn-selected-buttons").filter(has_text="reserved")
    assert bar.inner_text().split("\n")[0].strip() == "Selected 2 reserved"
    bar.locator("button[mode='cancel']").click()
    settle(page)

    assert sorted(body["id"] for body in cancels(page)) == ["zz-fresh", "zz-removed"]
    assert shown(page) == {"rows": {"zz-fresh": "Install", "zz-removed": "Try update\nSwitch Ver\nDisable\nUninstall",
                                    "zz-plain": "Install"}, "restart": False}
    assert page.errors == []


def test_a_failure_of_the_last_start_is_shown_once(page):
    open_manager(page, last_result=FAILURE, last_applied_at=APPLIED_AT)
    first = page.evaluate("dialogs")

    open_manager(page, last_result=FAILURE, last_applied_at=APPLIED_AT)
    page.reload()
    open_manager(page, last_result=FAILURE, last_applied_at=APPLIED_AT)

    assert len(first) == 1
    assert "zz-broken (install): Install(git-clone) error: the clone failed" in first[0]
    assert "zz-fresh" not in first[0] and "zz-gone" not in first[0]
    assert page.evaluate("dialogs") == []


def test_the_same_failure_of_a_later_start_is_shown_again(page):
    open_manager(page, last_result=FAILURE, last_applied_at=APPLIED_AT)
    open_manager(page, last_result=FAILURE, last_applied_at="2026-12-09T11:00:00+00:00")

    assert len(page.evaluate("dialogs")) == 1


def test_a_last_start_without_a_failure_shows_nothing(page):
    open_manager(page, last_result={key: FAILURE[key] for key in ("zz-fresh", "zz-gone")}, last_applied_at=APPLIED_AT)

    assert page.evaluate("dialogs") == []


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_the_node_usage_analyzer_shows_a_reserved_uninstall_with_a_cancel_button():
    source = JsSource(JS)
    formatter = source.lift_formatter("node-usage-analyzer.js", "id: 'action',")
    script = """
        %(sanitize)s
        %(labels)s
        %(label)s
        const formatter = %(formatter)s;
        const installed = {originalData: {state: 'enabled', version: '1.0.0'}};
        const reserved = {originalData: {state: 'enabled', version: '1.0.0', reserved: {kind: 'uninstall', version: null}}};
        process.stdout.write(JSON.stringify([formatter(null, installed), formatter(null, reserved)]));
    """ % {
        "sanitize": source.lift_declaration("common.js", "export function sanitizeHTML("),
        "labels": source.lift_span("common.js", "const RESERVED_KINDS", ";"),
        "label": source.lift_declaration("common.js", "export function reservedLabel("),
        "formatter": formatter,
    }
    installed, reserved = run_node(script)
    assert 'mode="uninstall"' in installed
    assert "Uninstall reserved" in reserved and 'mode="cancel"' in reserved and 'mode="uninstall"' not in reserved


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_rows_are_given_the_names_that_the_queue_routes_reserve_them_by():
    script = "%s\nprocess.stdout.write(JSON.stringify([reservationKey(%s), reservationKey(%s)]));" % (
        JsSource(JS).lift_declaration("common.js", "export function reservationKey("), json.dumps(ROWS[0]), json.dumps(ROWS[4]))
    assert run_node(script) == ["zz-fresh", "zz-git"]


def test_install_via_git_url_says_that_the_install_is_reserved_and_offers_the_restart(page):
    open_manager(page, rows=[ROWS[-1]], reserved={})
    page.evaluate("""() => {
        window.app = {extensionManager: {dialog: {prompt: async () => 'https://github.com/zz-example/zz-by-url'}}};
        server['/customnode/install/git_url'] = (body) => {
            server['/manager/reserved'].reserved['zz-by-url'] = {kind: 'install', version: 'unknown'};
            return [200, ''];
        };
    }""")

    page.locator(".cn-manager-install-url").click()
    page.wait_for_function("document.querySelector('.cn-manager-restart').checkVisibility()")

    assert [request["body"] for request in page.evaluate("requested") if request["path"] == "/customnode/install/git_url"] == [
        {"url": "https://github.com/zz-example/zz-by-url"}]
    assert "The install of 'https://github.com/zz-example/zz-by-url' is reserved." in page.evaluate("dialogs")[-1]
    assert page.errors == []


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_an_install_of_an_unknown_nodepack_is_not_named_a_switch():
    source = JsSource(JS)
    script = """
        %(sanitize)s
        const RESERVED_KINDS = %(kinds)s;
        %(label)s
        console.log(JSON.stringify([
            reservedLabel({kind: 'install', version: 'unknown'}, {state: 'disabled'}),
            reservedLabel({kind: 'install', version: 'nightly'}, {state: 'enabled'}),
            reservedLabel({kind: 'install', version: '1.2.0'}, {state: 'not-installed'}),
        ]));
    """ % {"sanitize": source.lift_declaration("common.js", "export function sanitizeHTML("),
           "kinds": line_containing(source.text("common.js"), "const RESERVED_KINDS = ").split(" = ", 1)[1].rstrip(";"),
           "label": source.lift_declaration("common.js", "export function reservedLabel(")}
    assert run_node(script) == ["Install reserved", "Switch to nightly reserved", "Install reserved"]


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_the_text_that_the_server_gives_is_shown_as_text():
    source = JsSource(JS)
    script = """
        %(sanitize)s
        %(labels)s
        %(key)s
        %(label)s
        const SHOWN_APPLY = 'shown';
        const stored = {};
        const localStorage = {getItem: key => stored[key] ?? null, setItem: (key, value) => { stored[key] = value; }};
        const shown = [];
        const show_message = html => shown.push(html);
        %(failures)s
        showFailedReservedActions({last_applied_at: 'a start', last_result: {
            'zz-<i>key</i>': {kind: 'install', status: 'error', msg: '<img src=x onerror=alert(1)>'},
            '/comfyui': {kind: 'update-comfyui', status: 'error', msg: 'Updating ComfyUI has failed.'}}});
        process.stdout.write(JSON.stringify([shown[0], reservedLabel({kind: 'install', version: '<b>1.2.0</b>'}, {state: 'enabled'})]));
    """ % {
        "sanitize": source.lift_declaration("common.js", "export function sanitizeHTML("),
        "labels": source.lift_span("common.js", "const RESERVED_KINDS", ";"),
        "key": source.lift_span("common.js", "const COMFYUI_KEY", ";"),
        "label": source.lift_declaration("common.js", "export function reservedLabel("),
        "failures": source.lift_span("common.js", "function showFailedReservedActions(", "\n}\n"),
    }
    dialog, label = run_node(script)
    assert "<img" not in dialog and "&lt;img src=x onerror=alert(1)&gt;" in dialog
    assert "<i>" not in dialog
    assert "<li>ComfyUI (update-comfyui): Updating ComfyUI has failed.</li>" in dialog
    assert label == "Switch to &lt;b&gt;1.2.0&lt;/b&gt; reserved"


@pytest.mark.skipif(NODE is None, reason="node is required to execute the lifted production JS")
def test_the_node_usage_analyzer_offers_no_uninstall_of_a_reserved_row():
    source = JsSource(JS)
    method = source.lift_span("node-usage-analyzer.js", "\trenderSelected() {", "\n\t}\n")
    script = """
        const analyzer = {
            grid: {getSelectedRows: () => [
                {originalData: {state: 'enabled'}},
                {originalData: {state: 'enabled', reserved: {kind: 'uninstall', version: null}}}]},
            ui: {showSelection: html => { analyzer.shown = html; }},
            %(method)s
        };
        analyzer.renderSelected();
        process.stdout.write(JSON.stringify([analyzer.selectedModels.length, analyzer.shown.includes('Selected <b>1</b> installed packages')]));
    """ % {"method": method.strip()}
    assert run_node(script) == [1, True]



def open_analyzer(page, rows, reserved={}):
    page.evaluate("""async ({module, rows, reserved}) => {
        window.requested = [];
        window.dialogs = [];
        window.app = {extensionManager: {dialog: {confirm: async () => true}}};
        window.server = {
            '/customnode/getlist': {channel: 'default', node_packs: Object.fromEntries(rows.map(row => [row.id, row]))},
            '/customnode/get_node_types_in_workflows': [],
            '/manager/queue/status': {total_count: 0, done_count: 0, in_progress_count: 0, is_processing: false},
            '/manager/queue/reset': {},
            '/manager/queue/uninstall': {},
            '/manager/queue/start': {},
            '/manager/reserved': {reserved, last_result: {}, last_applied_at: null},
            '/manager/reserved/cancel': %s,
        };
        const {app} = await import('/scripts/app.js');
        const {setManagerInstance} = await import(new URL('common.js', module).href);
        setManagerInstance({datasrc_combo: {value: 'cache'}});
        const {NodeUsageAnalyzer} = await import(module);
        NodeUsageAnalyzer.instance = new NodeUsageAnalyzer(app, null);
        NodeUsageAnalyzer.instance.show(NodeUsageAnalyzer.SortMode.BY_PACKAGE);
    }""" % CANCEL_ROUTE, {"module": EXTENSION + "node-usage-analyzer.js", "rows": rows, "reserved": reserved})
    page.wait_for_function("document.querySelector('.nu-manager-grid .tg-body button[mode=uninstall]') !== null")


def analyzer_shows(page):
    return page.evaluate("""() => ({
        action: document.querySelector('.nu-manager-grid .tg-body .cn-install-buttons')?.innerText.trim() ?? '',
        status: document.querySelector('.nu-manager-status').innerText.trim(),
        message: document.querySelector('.nu-manager-message').innerText.trim(),
        reserved: document.querySelector('.nu-manager-reserved').innerText.trim(),
    })""")


def analyzer_button(page, mode):
    page.evaluate("mode => document.querySelector(`.nu-manager-grid .tg-body button[mode=${mode}]`).click()", mode)
    settle(page)


def the_queue_ends(page, result, reserved):
    page.evaluate("""async ({result, reserved}) => {
        if(reserved) {
            server['/manager/reserved'].reserved['zz-used'] = {kind: 'uninstall', version: null};
        }
        const {api} = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {
            status: 'done', nodepack_result: {[Object.keys(result)[0]]: Object.values(result)[0]}, model_result: {},
            restart_required: reserved, done_count: 1, total_count: 1}}));
    }""", {"result": result, "reserved": reserved})
    page.wait_for_function("requested.some(request => request.path == '/manager/reserved')")
    settle(page)


RESTART = "The actions are reserved. Restart ComfyUI to carry them out, then refresh the browser."


def test_the_node_usage_analyzer_keeps_the_state_of_a_row_whose_uninstall_is_reserved_and_canceled(page):
    open_analyzer(page, [pack("zz-used", "enabled")])
    analyzer_button(page, "uninstall")
    the_queue_ends(page, {"a-row": "success"}, reserved=True)
    ended = analyzer_shows(page)
    analyzer_button(page, "cancel")
    assert [ended["action"].split(), ended["message"], ended["reserved"]] == [["Uninstall", "reserved", "Cancel"], "", RESTART]
    assert analyzer_shows(page)["action"] == "Uninstall"
    assert cancels(page) == [{"id": "zz-used"}]
    assert page.errors == []


@pytest.mark.parametrize("result, message", [("skip", ""), ("Cannot uninstall", "Cannot uninstall")], ids=["skip", "error"])
def test_the_node_usage_analyzer_says_reserved_only_when_its_queue_reserved_something(page, result, message):
    open_analyzer(page, [pack("zz-used", "enabled")])
    analyzer_button(page, "uninstall")
    the_queue_ends(page, {"a-row": result}, reserved=False)
    shown = analyzer_shows(page)
    assert [shown["action"], shown["message"], shown["reserved"]] == ["Uninstall", message, ""]
    assert page.errors == []


SWITCHES = {
    "zz-enable-other": ("enabled", {"kind": "enable", "version": "1.0.0"}, "Switch to 1.0.0 reserved"),
    "zz-enable-nightly": ("enabled", {"kind": "enable", "version": "nightly"}, "Switch to nightly reserved"),
    "zz-install-other": ("enabled", {"kind": "install", "version": "1.2.0"}, "Switch to 1.2.0 reserved"),
    "zz-enable": ("disabled", {"kind": "enable", "version": "1.0.0"}, "Enable reserved"),
    "zz-install-disabled": ("disabled", {"kind": "install", "version": "1.2.0"}, "Install reserved"),
}
SWITCH_ROWS = [pack(key, state, reserved=reserved) for key, (state, reserved, _) in SWITCHES.items()]


def test_a_reserved_enable_or_install_of_a_version_reads_as_a_switch_only_while_the_nodepack_is_enabled(page):
    open_manager(page, rows=SWITCH_ROWS, reserved={key: reserved for key, (_, reserved, _) in SWITCHES.items()})

    assert shown(page)["rows"] == {key: label + "\nCancel" for key, (_, _, label) in SWITCHES.items()}
    assert page.errors == []


def test_the_node_usage_analyzer_reads_a_reserved_enable_or_install_of_a_version_as_the_custom_nodes_manager_does(page):
    open_analyzer(page, SWITCH_ROWS + [pack("zz-used", "enabled")], {key: reserved for key, (_, reserved, _) in SWITCHES.items()})
    page.wait_for_function("document.querySelectorAll('.nu-manager-grid .tg-body button[mode=cancel]').length == %d" % len(SWITCHES))

    labels = page.evaluate("""() => {
        const rows = [...document.querySelectorAll('.nu-manager-grid .tg-body .tg-row')];
        return Object.fromEntries(rows.filter(row => row.querySelector('.nu-pack-name')).map(row => {
            const right = rows.find(other => other.getAttribute('row') == row.getAttribute('row') && other != row);
            return [row.querySelector('.nu-pack-name').innerText.trim(), right.querySelector('.cn-install-buttons').innerText.trim()];
        }));
    }""")
    assert labels == {**{key: label + "\nCancel" for key, (_, _, label) in SWITCHES.items()}, "zz-used": "Uninstall"}
    assert page.errors == []


def test_the_node_usage_analyzer_ignores_the_end_of_a_queue_that_it_did_not_start(page):
    open_analyzer(page, [pack("zz-used", "enabled")])
    the_queue_ends(page, {"a-row": "Cannot uninstall"}, reserved=True)
    shown = analyzer_shows(page)
    assert [shown["message"], "done" in shown["status"]] == ["", False]
    assert page.errors == []


def test_the_node_usage_analyzer_shows_the_end_of_its_queue_that_comes_before_the_answer_to_its_start(page):
    open_analyzer(page, [pack("zz-used", "enabled")])
    page.evaluate("""async () => {
        const {api} = await import('/scripts/api.js');
        server['/manager/queue/start'] = () => {
            api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {
                status: 'done', nodepack_result: {'a-row': 'Cannot uninstall'}, model_result: {}, restart_required: false,
                done_count: 1, total_count: 1}}));
            return [200, {}];
        };
    }""")
    analyzer_button(page, "uninstall")
    assert analyzer_shows(page)["message"] == "Cannot uninstall"
    assert page.errors == []


def test_the_node_usage_analyzer_whose_uninstall_was_refused_ignores_the_next_queue_end(page):
    open_analyzer(page, [pack("zz-used", "enabled")])
    page.evaluate("() => { server['/manager/queue/status'] = {total_count: 1, done_count: 0, in_progress_count: 1, is_processing: true}; }")
    analyzer_button(page, "uninstall")
    page.evaluate("() => { server['/manager/queue/status'].is_processing = false; }")
    the_queue_ends(page, {"a-row": "Cannot uninstall"}, reserved=False)
    assert analyzer_shows(page)["message"] == ""
    assert page.errors == []


def reserve_by_the_queue(page, keys, failed=()):
    page.evaluate("""() => {
        for(const path of ['/manager/queue/reset', '/manager/queue/install', '/manager/queue/start']) server[path] = '';
    }""")
    page.locator(".cn-manager-grid .tg-select-icon-all").click()
    page.locator(".cn-manager-selection button[mode='install']").click()
    page.wait_for_function("requested.some(request => request.path == '/manager/queue/start')")
    targets = {request["body"]["id"]: request["body"]["ui_id"] for request in page.evaluate("requested") if request["path"] == "/manager/queue/install"}
    page.evaluate("""async ({keys, result}) => {
        for(const key of keys) server['/manager/reserved'].reserved[key] = {kind: 'install', version: '1.0.0'};
        const {api} = await import('/scripts/api.js');
        api.dispatchEvent(new CustomEvent('cm-queue-status', {detail: {
            status: 'done', nodepack_result: result, model_result: {}, restart_required: keys.length > 0,
            done_count: Object.keys(result).length, total_count: Object.keys(result).length}}));
    }""", {"keys": list(keys), "result": {ui_id: ("Install failed: " + key if key in failed else "success") for key, ui_id in targets.items()}})
    settle(page)


def manager_says(page):
    return page.evaluate("""() => ({
        reserved: document.querySelector('.cn-manager').innerText.includes(%s),
        restart: document.querySelector('.cn-manager-restart').checkVisibility(),
        message: document.querySelector('.cn-manager-message').innerText.trim(),
    })""" % json.dumps(RESTART_SENTENCE))


RESTART_SENTENCE = "The actions are reserved. Restart ComfyUI to carry them out, then refresh the browser."


def test_a_cancel_of_the_last_reservation_takes_away_the_sentence_and_the_restart(page):
    open_manager(page, rows=[pack("zz-a")], reserved={})
    reserve_by_the_queue(page, ["zz-a"])
    reserved = manager_says(page)

    row_button(page, "zz-a", "cancel")

    assert [reserved["reserved"], reserved["restart"]] == [True, True]
    assert [manager_says(page)["reserved"], manager_says(page)["restart"]] == [False, False]
    assert page.errors == []


def test_a_cancel_of_one_of_two_reservations_keeps_the_sentence_and_the_restart(page):
    open_manager(page, rows=[pack("zz-a"), pack("zz-b")], reserved={})
    reserve_by_the_queue(page, ["zz-a", "zz-b"])

    row_button(page, "zz-a", "cancel")

    assert [manager_says(page)["reserved"], manager_says(page)["restart"]] == [True, True]
    assert shown(page)["rows"] == {"zz-a": "Install", "zz-b": "Install reserved\nCancel"}
    assert page.errors == []


def test_a_cancel_keeps_an_error_of_the_queue_on_the_message_line(page):
    open_manager(page, rows=[pack("zz-a"), pack("zz-b")], reserved={})
    reserve_by_the_queue(page, ["zz-b"], failed=["zz-a"])

    row_button(page, "zz-b", "cancel")

    assert manager_says(page) == {"reserved": False, "restart": False, "message": "Install failed: zz-a"}
    assert page.errors == []


def test_the_sentence_is_shown_with_the_restart_when_the_list_opens_with_a_reservation(page):
    open_manager(page, rows=[pack("zz-a", reserved={"kind": "install", "version": "1.0.0"})],
                 reserved={"zz-a": {"kind": "install", "version": "1.0.0"}})

    assert [manager_says(page)["reserved"], manager_says(page)["restart"]] == [True, True]


def test_the_node_usage_analyzer_takes_away_the_sentence_when_its_last_reservation_is_canceled(page):
    open_analyzer(page, [pack("zz-used", "enabled")])
    analyzer_button(page, "uninstall")
    the_queue_ends(page, {"a-row": "success"}, reserved=True)
    ended = page.evaluate("document.querySelector('.nu-manager').innerText.includes(%s)" % json.dumps(RESTART_SENTENCE))

    analyzer_button(page, "cancel")

    assert [ended, page.evaluate("document.querySelector('.nu-manager').innerText.includes(%s)" % json.dumps(RESTART_SENTENCE))] == [True, False]
    assert page.errors == []
