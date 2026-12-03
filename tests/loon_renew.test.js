#!/usr/bin/env node
/* DNSHE Loon 脚本行为回归：用桩替代 $httpClient / $notification，不访问真实 API。 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const scriptPath = path.join(__dirname, "..", "loon", "DNSHE_Renew.js");
const source = fs.readFileSync(scriptPath, "utf8");
const WAIT_MS = 1200;

const LIST_OK = items => ({
    status: 200,
    body: JSON.stringify({
        success: true,
        subdomains: items,
        pagination: { has_more: false },
    }),
});

function createRuntime(cases, config = "test:key:secret", argument = "RENEW_WINDOW_DAYS=0") {
    const requests = [];
    const notifications = [];
    let doneCount = 0;
    let cursor = 0;
    const httpClient = {
        get(params, callback) {
            const item = cases[cursor++] || LIST_OK([]);
            requests.push(["get", params]);
            callback(item.err || null, item.resp || { status: item.status }, item.body ?? "");
        },
        post(params, callback) {
            const item = cases[cursor++] || { status: 200, body: JSON.stringify({ success: true }) };
            requests.push(["post", params]);
            callback(item.err || null, item.resp || { status: item.status }, item.body ?? "");
        },
    };
    const sandbox = {
        console: { log() {} },
        setTimeout,
        Date,
        JSON,
        RegExp,
        String,
        Number,
        Array,
        Object,
        Promise,
        Error,
        isNaN,
        parseInt,
        $persistentStore: { read: () => config },
        $notification: { post: (...args) => notifications.push(args) },
        $httpClient: httpClient,
        $argument: argument,
        $done: () => { doneCount += 1; },
    };
    vm.createContext(sandbox);
    return {
        requests,
        notifications,
        report: () => notifications.map(args => args.join("\n")).join("\n"),
        done: () => doneCount,
        run: () => vm.runInContext(source, sandbox),
    };
}

function expect(condition, message) {
    if (!condition) throw new Error(message);
}

const wait = () => new Promise(resolve => setTimeout(resolve, WAIT_MS));

const scenarios = [
    {
        name: "success renewal",
        cases: () => [
            LIST_OK([{ id: 3, full_domain: "myapp.de5.net", status: "active" }]),
            { status: 200, body: JSON.stringify({ success: true, new_expires_at: "2028-05-01 00:00:00" }) },
        ],
        check: runtime => {
            expect(runtime.report().includes("成功续期 1"), "success count");
            expect(runtime.requests[1][1].body === JSON.stringify({ subdomain_id: 3 }), "renew body");
        },
    },
    {
        name: "422 numeric status is skipped",
        cases: () => [
            LIST_OK([{ id: 4, full_domain: "test.de5.net", status: "active" }]),
            { status: 422, body: JSON.stringify({ success: false, error_code: "renewal_not_yet_available" }) },
        ],
        check: runtime => {
            expect(runtime.report().includes("暂时不用续期 1"), "skipped count");
            expect(runtime.report().includes("失败 0"), "failed count");
        },
    },
    {
        name: "422 with err keeps body",
        cases: () => [
            LIST_OK([{ id: 5, full_domain: "test.de5.net", status: "active" }]),
            { status: 422, err: "HTTP status 422", body: JSON.stringify({ success: false, error_code: "renewal_not_yet_available" }) },
        ],
        check: runtime => expect(runtime.report().includes("暂时不用续期 1"), "skipped despite err"),
    },
    {
        name: "403 is a real failure",
        cases: () => [
            LIST_OK([{ id: 6, full_domain: "test.de5.net", status: "active" }]),
            { status: 403, body: JSON.stringify({ success: false, message: "renewal disabled" }) },
        ],
        check: runtime => {
            expect(runtime.report().includes("失败 1"), "failed count");
            expect(runtime.report().includes("renewal disabled (HTTP 403)"), "error text");
        },
    },
    {
        name: "HTTP 200 with success=false is a failure",
        cases: () => [
            { status: 200, body: JSON.stringify({ success: false, message: "malformed" }) },
        ],
        check: runtime => expect(runtime.report().includes("失败 1"), "list failure"),
    },
    {
        name: "permanent domains are not renewed",
        cases: () => [
            LIST_OK([
                { id: 8, full_domain: "forever.de5.net", status: "active", never_expires: 1 },
                { id: 9, full_domain: "far.de5.net", status: "active", expires_at: "2999-12-31 23:59:00" },
            ]),
        ],
        check: runtime => {
            expect(runtime.report().includes("永久 2"), "permanent count");
            expect(runtime.requests.length === 1, "no renew call");
        },
    },
    {
        name: "non-active and duplicate entries are skipped",
        cases: () => [
            LIST_OK([
                { id: 10, full_domain: "expired.de5.net", status: "expired" },
                { id: 10, full_domain: "expired.de5.net", status: "expired" },
            ]),
        ],
        check: runtime => {
            expect(runtime.report().includes("暂时不用续期 1"), "deduplicated skip");
            expect(runtime.requests.length === 1, "no renew call");
        },
    },
    {
        name: "invalid config stops after one done",
        cases: () => [],
        config: "",
        argument: "",
        check: runtime => {
            expect(runtime.done() === 1, "done once");
            expect(runtime.requests.length === 0, "no http call");
        },
    },
    {
        name: "list auth failure keeps error code",
        cases: () => [
            { status: 401, body: JSON.stringify({ success: false, error_code: "auth_invalid_credentials", message: "Invalid API key" }) },
        ],
        check: runtime => {
            expect(runtime.report().includes("失败 1"), "failed count");
            expect(runtime.report().includes("auth_invalid_credentials"), "error code");
        },
    },
];

async function main() {
    for (const scenario of scenarios) {
        const runtime = createRuntime(scenario.cases(), scenario.config, scenario.argument);
        runtime.run();
        await wait();
        scenario.check(runtime);
        process.stdout.write(`ok - ${scenario.name}\n`);
    }
    process.stdout.write(`DNSHE Loon behavior tests: ${scenarios.length}/${scenarios.length} passed\n`);
}

main().catch(error => {
    console.error(`not ok - ${error.message}`);
    process.exit(1);
});
