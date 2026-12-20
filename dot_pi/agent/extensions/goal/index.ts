import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { StringEnum } from "@earendil-works/pi-ai";
import { Type } from "typebox";

type Goal = { version: 1; text: string };

const MAX_CONTINUATIONS = 20;

function isGoal(data: unknown): data is Goal {
	if (!data || typeof data !== "object") return false;
	const goal = data as Partial<Goal>;
	return goal.version === 1 && typeof goal.text === "string";
}

export default function (pi: ExtensionAPI) {
	let goal = "";
	let continuations = 0;
	let blocked = false;
	let capNotified = false;

	function resetPush() {
		continuations = 0;
		blocked = false;
		capNotified = false;
	}

	function directive(text: string) {
		return [
			"The user's standing goal for this session is:",
			text,
			"",
			"Keep working toward this goal across turns. Call goal_update with status \"done\" and a note with the evidence only once the goal is fully met and verified. If you cannot proceed without the user's decision, call goal_update with status \"blocked\" with the question as the note, then ask the user.",
		].join("\n");
	}

	function clearGoal(ctx: ExtensionContext) {
		goal = "";
		pi.appendEntry("goal", { version: 1, text: "" } satisfies Goal);
		updateWidget(ctx);
		resetPush();
	}

	function updateWidget(ctx: ExtensionContext) {
		if (ctx.mode !== "tui") return;
		if (!goal) {
			ctx.ui.setWidget("goal", undefined);
			return;
		}
		const summary = goal.replace(/\s+/g, " ");
		ctx.ui.setWidget("goal", [
			`Goal: ${summary.length > 100 ? `${summary.slice(0, 99)}…` : summary}`,
		]);
	}

	function restore(ctx: ExtensionContext) {
		goal = "";
		for (const entry of ctx.sessionManager.getBranch()) {
			if (entry.type === "custom" && entry.customType === "goal" && isGoal(entry.data)) {
				goal = entry.data.text.trim();
			}
		}
		resetPush();
		updateWidget(ctx);
	}

	pi.on("session_start", (_event, ctx) => restore(ctx));
	pi.on("session_tree", (_event, ctx) => restore(ctx));

	pi.registerCommand("goal", {
		description: "Set, show, or clear the current goal",
		handler: async (args, ctx) => {
			const text = args.trim();
			if (text) {
				if (text === "clear") {
					clearGoal(ctx);
				} else {
					goal = text;
					resetPush();
					pi.appendEntry("goal", { version: 1, text: goal } satisfies Goal);
					updateWidget(ctx);
					await pi.sendMessage(
						{ customType: "goal", content: `${directive(goal)}\n\nStart working toward this goal now.`, display: true },
						{ triggerTurn: true, deliverAs: "steer" },
					);
				}
			}
			ctx.ui.notify(goal ? `Goal: ${goal}` : "No goal is set. Use /goal TEXT to set one.", "info");
		},
	});

	pi.registerTool({
		name: "goal_update",
		label: "Goal Update",
		description: "Mark the session goal done once it is fully met and verified, or blocked when it needs the user's decision.",
		promptSnippet: "Mark the session goal done or blocked",
		parameters: Type.Object({
			status: StringEnum(["done", "blocked"] as const),
			note: Type.String({ description: "Evidence that the goal is done, or the question blocking it" }),
		}),
		annotations: { readOnlyHint: true },
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			if (!goal) throw new Error("goal_update: no goal is set");
			if (params.status === "done") {
				clearGoal(ctx);
				ctx.ui.notify(params.note, "info");
				return { content: [{ type: "text", text: "Goal marked done." }], details: undefined };
			}
			blocked = true;
			ctx.ui.notify(params.note, "info");
			return { content: [{ type: "text", text: "Goal marked blocked. Waiting for the user's answer." }], details: undefined };
		},
	});

	pi.on("input", (event) => {
		if (event.source !== "extension") resetPush();
	});

	pi.on("before_agent_start", (event) => {
		if (goal) {
			event.systemPromptOptions.sections.goal = directive(goal);
		} else {
			delete event.systemPromptOptions.sections.goal;
		}
	});

	pi.on("agent_before_settle", (event, ctx) => {
		if (!goal || event.outcome !== "completed" || blocked) return;
		if (continuations >= MAX_CONTINUATIONS) {
			if (!capNotified) {
				capNotified = true;
				ctx.ui.notify(`Goal stopped pushing after ${MAX_CONTINUATIONS} continuations. The next prompt resumes it.`, "warning");
			}
			return;
		}
		continuations++;
		return {
			entries: [
				...event.entries,
				{
					type: "custom_message",
					customType: "goal",
					content: [
						"The goal is not marked done:",
						goal,
						"",
						"Continue working toward it. If it is fully met and verified, call goal_update with status \"done\" and a note with the evidence. If you are blocked on the user, call goal_update with status \"blocked\" with the question as the note and ask the user.",
					].join("\n"),
					display: true,
				},
			],
			continue: true,
		};
	});
}
