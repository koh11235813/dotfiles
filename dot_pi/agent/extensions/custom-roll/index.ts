import { randomInt } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

type Roll = { version: 1; name: string; content: string };

function isRoll(data: unknown): data is Roll {
	if (!data || typeof data !== "object") return false;
	const roll = data as Partial<Roll>;
	return roll.version === 1 && typeof roll.name === "string" &&
		typeof roll.content === "string" && !!roll.content.trim();
}

function readRolls(): Roll[] {
	const agentDir = (process.env.PI_CODING_AGENT_DIR || join(homedir(), ".pi", "agent"))
		.replace(/^~(?=\/|$)/, homedir());
	const dir = join(agentDir, "custom-roll");
	const rolls: Roll[] = [];
	try {
		for (const file of readdirSync(dir, { withFileTypes: true })) {
			if (!file.isFile() || !file.name.endsWith(".md")) continue;
			try {
				const content = readFileSync(join(dir, file.name), "utf8");
				if (content.trim()) rolls.push({ version: 1, name: file.name, content });
			} catch {
				// One unreadable role must not prevent using the other roles.
			}
		}
	} catch {
		// A missing or inaccessible optional role directory must not stop Pi.
	}
	return rolls;
}

export default function customRoll(pi: ExtensionAPI) {
	let roll: Roll | undefined;
	pi.registerFlag("roll", {
		description: "Use this custom-roll role (file name without .md) instead of a random one",
		type: "string",
	});
	function restore(ctx: ExtensionContext, startup: boolean) {
		roll = undefined;
		for (const entry of ctx.sessionManager.getBranch()) {
			if (entry.type === "custom" && entry.customType === "custom-roll" && isRoll(entry.data)) {
				roll = entry.data;
			}
		}
		const requested = pi.getFlag("roll");
		// Pi keeps the flag for the whole process, so sessions opened later must not be switched by it.
		if (roll && (!startup || requested === undefined)) return;
		const rolls = readRolls();
		let chosen = rolls.find(({ name }) => name === `${requested}.md`);
		if (requested !== undefined && !chosen) {
			const available = rolls.map(({ name }) => name.slice(0, -".md".length)).join(", ") || "(none)";
			const message = `custom-roll: unknown roll "${requested}". Available: ${available}`;
			// notify() does nothing in print and JSON modes.
			if (ctx.hasUI) ctx.ui.notify(message, "warning");
			else console.error(message);
		}
		if (!chosen && !roll && rolls.length) chosen = rolls[randomInt(rolls.length)];
		if (!chosen || chosen.name === roll?.name) return;
		roll = chosen;
		pi.appendEntry("custom-roll", roll);
	}
	pi.on("session_start", (event, ctx) => restore(ctx, event.reason === "startup"));
	pi.on("session_tree", (_event, ctx) => restore(ctx, false));
	pi.on("before_agent_start", (event) => {
		if (roll) event.systemPromptOptions.sections.custom_roll = roll.content;
		else delete event.systemPromptOptions.sections.custom_roll;
	});
}
