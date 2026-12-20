import assert from "node:assert/strict";
import { test } from "node:test";
import { SessionManager } from "@earendil-works/pi-coding-agent";
import goal from "../index.ts";
import { extensionHost } from "../../../tests/extension-host.ts";

type Draft = { type: string; customType?: string; content?: unknown; display?: boolean };
type Settle = { entries?: Draft[]; continue?: boolean } | undefined;
type Tool = { annotations?: { readOnlyHint?: boolean }; promptSnippet?: string; execute: Function };

/** goal を読み込み、セッションを始めたホスト。 */
async function host() {
	const app = extensionHost();
	goal(app.pi);
	await app.emit("session_start");
	return app;
}

/**
 * モデルが止まろうとした時の最終境界。正常に終わった応答を既定にする。
 * 実際の pi では、モデルが返答で終えた直後の context.canContinue は、最後が assistant なので常に false になる。
 */
function settle(app: ReturnType<typeof extensionHost>, event: Record<string, unknown> = {}) {
	return app.emit("agent_before_settle", {
		entries: [], continue: false, outcome: "completed", context: { canContinue: false }, ...event,
	}) as Promise<Settle>;
}

function tool(app: ReturnType<typeof extensionHost>) {
	const registered = app.registeredTools.get("goal_update") as unknown as Tool | undefined;
	assert.ok(registered, "goal_update を登録していない");
	return registered;
}

function report(app: ReturnType<typeof extensionHost>, status: "done" | "blocked", note: string) {
	return tool(app).execute("call-1", { status, note }, undefined, undefined, app.ctx);
}

/** 人間の入力。待機中の依頼も、作業中に送った steer / followUp も input を通る。 */
function userPrompt(app: ReturnType<typeof extensionHost>, event: Record<string, unknown> = {}) {
	return app.emit("input", { text: "next", source: "interactive", ...event });
}

function text(content: unknown) {
	return typeof content === "string" ? content : JSON.stringify(content);
}

test("goal のセクションは目的の本文に加えて、達成時に goal_update を呼ぶ指示をモデルに渡す", async () => {
	const app = await host();
	await app.command("goal", "ログインを修正。APIは変更しない。");
	const section = (await app.prompt()).goal ?? "";
	assert.match(section, /APIは変更しない/);
	assert.match(section, /goal_update/);
});

test("goal_update は guard に確認されずに通る読み取り専用の道具として、tools 欄に載る", async () => {
	const app = await host();
	assert.equal(tool(app).annotations?.readOnlyHint, true);
	assert.ok(tool(app).promptSnippet);
});

test("/goal で目的を設定すると、目的を書いたメッセージを、待機中なら新しい実行として、作業中なら steer として届ける", async () => {
	const app = await host();
	await app.command("goal", "README を英訳する");
	const sent = app.messages.at(-1);
	assert.ok(sent, "目的を設定してもモデルに何も送っていない");
	assert.match(text(sent.message.content), /README を英訳する/);
	// 待機中か作業中かは pi が送る時点で判定する。ctx.isIdle() は compact 中も false になり、そこで steer だけを渡すと実行が始まらない。
	assert.equal(sent.options?.triggerTurn, true);
	assert.equal(sent.options?.deliverAs, "steer");
});

test("/goal の表示と clear は、モデルにメッセージを送らない", async () => {
	const app = await host();
	await app.command("goal");
	await app.command("goal", "clear");
	assert.equal(app.messages.length, 0);
});

test("目的が未達のままモデルが止まろうとすると、目的を書いた指示を足して継続させる", async () => {
	const app = await host();
	await app.command("goal", "全テストを通す");
	const earlier: Draft = { type: "custom", customType: "other" };
	const result = await settle(app, { entries: [earlier] });
	assert.equal(result?.continue, true);
	assert.deepEqual(result?.entries?.[0], earlier, "他の extension が提案した entry を落としている");
	const nudge = result?.entries?.at(-1);
	assert.equal(nudge?.type, "custom_message");
	assert.match(text(nudge?.content), /全テストを通す/);
	assert.match(text(nudge?.content), /goal_update/);
});

test("目的が無い時と、応答が正常終了でない時は、止まるのを妨げない", async () => {
	const app = await host();
	assert.equal((await settle(app))?.continue, undefined);
	await app.command("goal", "全テストを通す");
	assert.equal((await settle(app, { outcome: "error" }))?.continue, undefined);
	assert.equal((await settle(app, { outcome: "aborted" }))?.continue, undefined);
});

test("goal_update の done で目的を解除し、表示を消し、以後は継続させず、再開しても戻らない", async () => {
	const app = await host();
	await app.command("goal", "全テストを通す");
	await report(app, "done", "node tests/run.mjs が通った");
	assert.equal((await settle(app))?.continue, undefined);
	assert.equal((await app.prompt()).goal, undefined);
	assert.equal([...app.widgets.values()].filter(Boolean).length, 0);
	assert.match(app.notices.join("\n"), /node tests\/run.mjs が通った/);
	const resumed = extensionHost();
	resumed.replaceSession(SessionManager.inMemory(process.cwd(), undefined, [app.manager.getHeader()!, ...app.manager.getEntries()]));
	goal(resumed.pi);
	await resumed.emit("session_start", { reason: "resume" });
	assert.equal((await resumed.prompt()).goal, undefined);
	assert.equal((await settle(resumed))?.continue, undefined);
});

test("goal_update の blocked は人間に知らせて今回の依頼の間は継続させず、次の依頼から再び継続させる", async () => {
	const app = await host();
	await app.command("goal", "全テストを通す");
	await report(app, "blocked", "DB の接続先を教えてほしい");
	assert.match(app.notices.join("\n"), /DB の接続先を教えてほしい/);
	assert.equal((await settle(app))?.continue, undefined);
	assert.match((await app.prompt()).goal ?? "", /全テストを通す/, "blocked で目的そのものを消している");
	await userPrompt(app);
	assert.equal((await settle(app))?.continue, true);
});

test("目的が無い時の goal_update は失敗する", async () => {
	const app = await host();
	await assert.rejects(async () => report(app, "done", "x"));
});

test("1 回の依頼の中で継続させる回数には上限があり、次の依頼で数え直す", async () => {
	const app = await host();
	await app.command("goal", "全テストを通す");
	const before = app.notices.length;
	let pushes = 0;
	while ((await settle(app))?.continue === true) {
		pushes++;
		assert.ok(pushes <= 100, "継続が止まらない");
	}
	assert.equal(pushes, 20);
	assert.ok(app.notices.slice(before).some((notice) => /20/.test(notice)), "上限で止めたことを人間に知らせていない");
	await userPrompt(app);
	assert.equal((await settle(app))?.continue, true);
});

test("新しく設定した目的は、それまでの継続回数と blocked を引き継がない", async () => {
	const app = await host();
	await app.command("goal", "一つ目");
	await report(app, "blocked", "質問");
	await app.command("goal", "二つ目");
	assert.equal((await settle(app))?.continue, true);
});

test("blocked の後、作業中に人間が steer や followUp で答えると、同じ実行の中で再び継続させる", async () => {
	for (const streamingBehavior of ["steer", "followUp"]) {
		const app = await host();
		await app.command("goal", "全テストを通す");
		await report(app, "blocked", "DB の接続先を教えてほしい");
		await userPrompt(app, { streamingBehavior });
		assert.equal((await settle(app))?.continue, true, streamingBehavior);
	}
});

test("他の extension が送った入力では、blocked と継続回数を戻さない", async () => {
	const app = await host();
	await app.command("goal", "全テストを通す");
	await report(app, "blocked", "質問");
	await userPrompt(app, { source: "extension" });
	assert.equal((await settle(app))?.continue, undefined);
});
