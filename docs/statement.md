
Agentic AI Hackathon 2.0: Official Problem Statement
Overview
Build an agent that remembers. Every team must give its agent persistent, graph-based memory with Cognee and build the project with a coding agent tracked by Entire, so you can show what your agent learned and how your team's decisions shaped the project.
Event: Tuesday, December 15, 2026 · 9:30 AM – 7:00 PM PST
Location: AWS Builder Loft, 525 Market St, 2nd Floor, San Francisco, CA
Theme: Agents With Memory, Powered by Cognee and Entire
Problem Statement
Build an agent that remembers. Pick one task that gets easier when your agent remembers something from last time. Give it two small sources of information and use Cognee to recall what it needs. In your demo, start a fresh conversation and show one answer or action that depends on what the agent learned earlier.
Build with Entire. As you build, Entire links your coding-agent sessions to your commits. Pick one decision your team made and open its checkpoint. Show us what you tried, what you learned, and how that changed the project. For a stretch goal, give that checkpoint to your app so it can answer a question about its own development.
Core Challenge
Design and build an agentic application where Cognee is the memory layer and Entire links your coding-agent sessions to your commits as you build.
Cognee: the agent's memory
* Knowledge graph memory: Ingest data in any format (text, PDFs, docs, chat logs, code, tickets) and let Cognee build a knowledge graph plus vector index from it, so your agent can find information by meaning and by relationship.
* Four core operations: remember (store and build the graph), recall (query memory, auto-routed to the best search strategy), improve (refine memory from feedback) and forget (remove data).
* Session + long-term memory: Use session_id for fast per-conversation memory that syncs into the permanent graph in the background, so the agent remembers across restarts.
* Cognee MCP server: Expose memory as MCP tools so any MCP client (Claude, Cursor, OpenAI Agents SDK, LangGraph, custom) can read and write it at runtime.
* Ontology grounding and isolation: Ground the graph in your domain's ontology and keep users or tenants separated.
Build with Entire
* Linked checkpoints: When you commit work your coding agent did in a tracked session, Entire creates a checkpoint linked to that commit.
* Clean history: Entire never adds commits to your branch. Checkpoints live as Git refs under refs/entire/checkpoints/ and are pushed with your code.
* Explain, search, resume: entire checkpoint explain <id> shows the scoped prompts and files behind a checkpoint; add --full to read the full parsed transcript. entire search "<query>" --compact finds matching records and snippets, and entire session resume picks up where a session stopped.
* Trails and review agents: On a Trail with the relevant project review agents configured, those agents score the change for risk, drift and security and raise findings you can act on.
* Works with the agent you already use: Claude Code, Codex, Cursor, Copilot CLI, OpenCode, Gemini CLI, Factory AI Droid and more.
Mandatory Requirements
Every submission must meet all five to qualify for judging.
1. Two small sources in Cognee: Load at least two distinct sources of information into Cognee, such as an incident note and a support ticket, or a design doc and a chat log. Keep them small and use sample data.
2. Runtime recall: Your agent must call Cognee (recall/search, the SDK, the API server or the Cognee MCP server) while it runs. Answers pre-computed once and hard-coded into the app do not count.
3. Memory across a fresh start: In your demo, start a fresh conversation (or restart the app) and show one answer or action that depends on what the agent learned earlier. Memory that only lives in the current context window does not count.
4. Built with Entire, with one decision checkpoint: Get your repo onto Entire and run entire enable before your first coding-agent change; a template repo with an existing commit is fine. Push your checkpoints with your code. In your demo, pick one decision your team made, open its checkpoint, and show what you tried, what you learned, and how that changed the project.
5. Load-bearing integration: Memory must be central to the product. If your app works the same with Cognee removed, it will be disqualified.
Bonus Criteria (Extra Points)
* Your app explains its own development (stretch goal): Give your decision checkpoint to your app, as its entire checkpoint explain excerpt plus the checkpoint ID loaded into Cognee, so it can answer a question about how it was built.
* Memory that learns: Use improve or a feedback loop so the graph gets better from user corrections, ratings or outcomes during the demo.
* Cognee MCP server: Your agent reads and writes memory through the Cognee MCP server rather than only the Python SDK.
* Ontology grounding: You supply a domain ontology so the graph uses your business's real entities and relations instead of generic ones.
* Multi-agent shared memory: Two or more agents read and write the same Cognee graph, with user or tenant isolation where it matters.
* Agent actions, not just answers: Your agent takes real actions (creates a ticket, opens a PR, sends a message, updates a record) based on what it recalls.
* Entire Trails and review agents: Open a Trail on your repo with the relevant project review agents configured, and act on at least one finding.
* Visible memory: Your UI shows the knowledge graph or the memory behind an answer, so users can see why the agent said what it said.
* Secure the App: Use Snyk (see information below) to scan your agent’s repository for Security Vulnerabilities, and fix those to score more points.
Problem Tracks
Pick one track. Every track uses the same mandatory stack; the table shows where Cognee and Entire carry the most weight in each.
Track	The bottleneck	What to build with Cognee	How Entire fits
1. Codebase Brain	Engineers lose hours asking "why is this code like this?" and digging through old PRs and Slack.	A graph of the repo, PRs, design docs and decisions. The agent answers why-questions with sources.	Ingest Entire checkpoints so the agent knows the prompts and reasoning behind each commit.
2. Persistent Personal Agent	Assistants forget your preferences, projects and past requests every session.	Session plus long-term memory per user. The agent learns preferences and improves from feedback.	Build with Entire; show how memory features were developed and iterated through checkpoints.
3. Multi-Agent Teams With Shared Memory	Multiple agents duplicate work and contradict each other because they share no context.	One Cognee graph several agents read and write, with isolation per user or tenant.	Each agent's coding session is tracked; use entire session resume to hand work between agents and people.
4. AI Code Review and Governance	Reviewers can't see why AI-written code was written, so risky changes slip through.	A graph of past incidents, review comments, standards and decisions the reviewer agent checks against.	Use entire checkpoint explain, Trails and review agents as the input the reviewer reasons over.
5. Company Brain	Answers are scattered across docs, tickets, chats and wikis, and new hires ask the same questions.	An ontology-grounded graph across at least two internal sources. The agent answers and takes actions.	Build with Entire; bonus if the brain also learns from the team's own coding sessions.
6. Developer Onboarding Copilot	New developers take weeks to ramp on a codebase and its unwritten rules.	A graph of code, docs and past sessions. The agent builds a personalised ramp-up path and remembers progress.	Past Entire sessions show newcomers how senior engineers actually work in this repo.
7. Open Innovation	Any workflow where an agent fails because it forgets context.	Cognee as the long-term memory for your own original agent.	Build with Entire; the more your product uses its session data, the better.
Project Ideas by Track
These are starting points. Teams may take an idea as written, remix it, or bring their own.
Track 1: Codebase Brain
* WhyBot: A Slack or CLI bot that answers "why does this function retry three times?" by recalling the Entire checkpoint, the prompt that produced it and the linked design doc.
* Decision Ledger: Automatically extracts architecture decisions from Entire sessions and PRs into a Cognee graph, then warns when a new change contradicts an earlier decision.
* Dead-End Detector: Before a developer starts a task, the agent recalls approaches already tried and abandoned in past sessions.
Track 2: Persistent Personal Agent
* Chief of Staff Agent: Remembers your projects, people and commitments across email and meeting notes, and drafts follow-ups that reference past context.
* Research Companion: Reads papers and articles with you over weeks, links concepts across them in a graph, and recalls what you concluded last time.
* Learning Tutor: Remembers what a student already knows and where they struggled, and uses improve to adapt explanations from feedback.
Track 3: Multi-Agent Teams With Shared Memory
* Agent Standup: A planner, coder and tester agent share one Cognee graph of tasks, findings and blockers, and post a daily standup from it.
* Support Swarm: Triage, research and reply agents share memory of each customer, so no agent asks a question another already answered.
* Hand-off Desk: A human starts a task in a coding agent, the agent stops, and another agent resumes it using entire session resume plus Cognee context.
Track 4: AI Code Review and Governance
* Context-Aware Reviewer: Reads entire checkpoint explain for each PR, compares the agent's stated intent with the diff, and flags mismatches.
* Incident Memory Guard: Remembers past outages and their root causes, and blocks or flags PRs that reintroduce the same pattern.
* Policy Copilot: Grounds team coding standards in an ontology and explains each review finding with the rule and precedent behind it.
Teams in this track get a prepared repo with a working Trail, the relevant project review agents configured, and one sample finding to start from.
Track 5: Company Brain
* Ops Knowledge Agent: Connects runbooks, tickets and incident chats into a graph and answers on-call questions with linked sources.
* Sales Memory: Remembers every customer conversation, objection and commitment, and preps reps before calls.
* Policy Navigator: Turns HR, legal or compliance docs into a graph and answers questions with the exact clause and related policies.
Track 6: Developer Onboarding Copilot
* Ramp Plan Generator: Builds a first-week plan from the repo graph and the newcomer's background, and tracks progress across sessions.
* Replay a Senior: Lets a new hire replay how a senior engineer solved a real task, step by step, from Entire checkpoints.
* Ask-the-Repo Mentor: Answers onboarding questions and remembers which ones each person already asked.
Track 7: Open Innovation
* Any agent where memory is the difference between a demo and a product: healthcare admin, legal research, event operations, recruiting, personal finance tracking, education and more.
How to Use Cognee
Cognee is an open-source AI memory platform: it turns your data into a knowledge graph plus vector index that your agent can recall from across sessions. Docs: docs.cognee.ai · Code: github.com/topoteretes/cognee
Success check: load your two sample files, quit, rerun only the ask step, and get an answer grounded in that sample data. That restart is exactly what judges will look for.
1. Set up a Python environment
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install cognee
2. Check the install (no API key needed)
cognee-cli demo
This runs against a bundled graph, so you can confirm Cognee works before you configure a provider.
3. Configure one provider (OpenAI)
Create a .env file in your project root:
LLM_PROVIDER="openai"
LLM_API_KEY="sk-..."
Other providers are supported; see the LLM provider docs on docs.cognee.ai. Never commit .env to your public repo.
4. One script, two commands: load and ask
Save as memory_app.py. It loads every file in data/ (the starter repo's incident note and support ticket):
import asyncio
import pathlib
import sys

import cognee

DATASET = "starter"


async def load():
    for path in sorted(pathlib.Path("data").glob("*")):
        text = path.read_text()
        await cognee.remember(f"Source: {path.name}\n\n{text}", dataset_name=DATASET)
        print(f"Loaded {path.name}")
    print("Done. You can quit now; memory is stored on disk.")


async def ask(question):
    results = await cognee.recall(question)
    for result in results:
        print(result)


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "load":
        asyncio.run(load())
    elif command == "ask":
        asyncio.run(ask(" ".join(sys.argv[2:])))
    else:
        print('Usage: python memory_app.py load | ask "your question"')
5. Prove the restart
python memory_app.py load
# quit, open a new terminal, activate the venv again, then:
python memory_app.py ask "What caused the incident and which ticket is related?"
The answer should name details that appear only in your sample files. If it does, your agent has memory that survives a fresh start; build your product on top of that.
Going further: cognee-cli -ui opens a local UI to explore the graph. The Cognee MCP server (docker run -e TRANSPORT_MODE=http --env-file ./.env -p 8000:8000 --rm -it cognee/cognee-mcp:main) exposes memory to any MCP client. Use improve to refine memory from feedback and forget to remove data.
Tips for the sprint
* Keep one dataset per memory domain (for example docs, tickets, checkpoints) so you can show which source an answer came from.
* Get the success check passing in the first hour, before you build any UI.
* Show the graph or the source behind an answer in your demo.
How to Build with Entire
Entire links your coding-agent sessions to your commits, so your team can show how its decisions were made. Get the current installer from entire.com; installation and mirroring instructions are in the Entire docs.
1. Start from the starter repo
Organizers provide a public GitHub starter repo with a README and two tiny sample files in data/: a short incident note and a support ticket. Use it as a template for your team's own public repo. It already has a commit, which is fine: what matters is enabling Entire before your first coding-agent change.
2. Connect your repo to Entire
The repository owner does this once per team:
1. Install the Entire GitHub App for your repo.
2. Run entire login.
3. Run entire repo mirror add to mirror the GitHub repo on Entire.
4. Clone it through Entire: entire repo clone gh/<owner>/<repo>.
5. Inside the clone, run entire enable and select your coding agent.
6. Run entire status to confirm the session is tracked.
Teammates clone with the same entire repo clone command and run entire enable in their own clone.
3. Make one checkpoint in the first 15 minutes
1. Ask your coding agent to make a small change using the sample files, for example a script that prints the incident note's title.
2. Commit the change.
3. Run entire checkpoint list and find the new checkpoint.
4. Inspect it with entire checkpoint explain <id>; add --full to read the full parsed transcript.
5. Push, then have a teammate open the pushed checkpoint on Entire.
If any step fails, flag a mentor right away; this check runs during the kickoff walkthrough so access problems surface while mentors are in the room.
4. Mind what you publish
Your submission repo is public, and checkpoints include prompts and transcripts. Use sample data only, and inspect what each session captured (entire checkpoint explain <id> --full) before you push.
Commands you will use today
Command	What it does
entire status	Shows current sessions and where checkpoints will upload
entire checkpoint list	Lists checkpoints on this branch
entire checkpoint explain <id>	Shows the scoped prompts and files behind a checkpoint (--full for the full parsed transcript)
entire search "<query>" --compact	Finds matching records and snippets, handy for locating a checkpoint ID
entire session resume <branch>	Restores a branch's sessions in your coding agent
entire trail create / entire trail show	Opens a Trail for a change and shows findings from its configured review agents
Tips for the sprint
* Commit small and often: each commit of tracked agent work gets its own linked checkpoint.
* When your team makes a real decision (an approach dropped, a design changed), note the checkpoint ID. That is your demo story.
* Two teammates can run separate agent sessions in separate Git worktrees without conflicts.
How Cognee and Entire Work Together
The stretch goal closes the loop: one real checkpoint from your build becomes a second identifiable source in your agent's memory, next to the incident note.
1. Pick one known checkpoint. Choose the checkpoint behind the decision you will demo. If you need to find its ID, entire search "<query>" --compact returns matching records and snippets, or use entire checkpoint list.
2. Inspect its explanation. Run entire checkpoint explain <id> (add --full for the full parsed transcript) and read what it shows.
3. Save the relevant excerpt with its ID. Copy the part that explains the decision into a file in data/, starting with the checkpoint ID so the source is traceable.
4. Load it alongside the incident note. Rerun the Cognee load step so the excerpt sits in memory with your other sample data.
5. Ask about your own development. Restart and run the ask step with a question only that checkpoint can answer.
entire checkpoint explain <id>
# copy the relevant excerpt into data/checkpoint_<id>.md, with the ID on the first line
python memory_app.py load
# fresh terminal:
python memory_app.py ask "Why did we change how retries work, and which checkpoint shows it?"
For a WhyBot-style project, this gives the agent two identifiable sources (the incident note and the checkpoint excerpt) and an answer your team can check against the checkpoint itself.
How to Use Snyk
1. Sign up for a free account
Sign up for a free Snyk account at tinyurl.com/snykhackathon. For best results, sign up using your GitHub account.
2. Enable Snyk Code (SAST)
Log in to Snyk, navigate to Settings, and enable Snyk Code (SAST) to scan your source code for security vulnerabilities.

3. Identify and fix security vulnerabilities (code and open source)
Use either the Snyk CLI or the Snyk integration with an agentic tool (recommended) to scan and fix issues across open-source dependencies (SCA) and custom code (SAST):
* Using Snyk MCP Integration with Agentic code tools: Follow the instructions on https://docs.snyk.io/agent-security/agentic-security-with-snyk-studio/quickstart-guides to connect the Snyk MCP server to your Agentic tool (Claude Code, Codex, Cursor, etc) to automatically inspect your code for security issues, and propose security fixes directly.
Note: Once the integration is done, you can write a prompt on your agentic tool saying for example, "Scan for security vulnerabilities on my code and 3rd party libraries using Snyk, and use the context returned by Snyk to fix those vulnerabilities"
Judging Criteria
Judges score each project on five weighted criteria; projects where memory feels bolted on will be scored down.
Criterion	Weight	What judges look for
Depth of Cognee integration	25%	Graph memory that is load-bearing, recalled at runtime and persistent across sessions
Technical execution	25%	A working demo, clean architecture, sensible error handling
Real-world impact	20%	A real bottleneck solved, with a clear user and measurable time saved
Use of Entire	15%	A clear decision story from a real checkpoint: what you tried, what you learned, what changed; extra credit for giving that checkpoint to your app or using a Trail
Demo and storytelling	10%	A clear before-and-after, visible memory, a tight live demo
Security	5%	Code is free of security vulnerabilities. Judges can use https://github.com/javiergarza-snyk/app-security-score to get a security score on a GitHub repo
Schedule and Submission
Submissions close at 4:30 PM PST; the Top 5 demo live from 6:00 PM.
Time (PST)	What happens
9:30 AM	Check-in and breakfast (physical government photo ID required)
10:00 AM	Kickoff, problem statement walkthrough, Cognee and Entire talks, and a live first-checkpoint check with every team
10:30 AM	Hacking begins
1:00 PM	Lunch and mentor office hours
4:30 PM	Submission deadline
4:45 PM	Judging rounds at team tables
6:00 PM	Top 5 finalist demos on stage
6:45 PM	Winners announced and networking
7:00 PM	Event ends
Pre-hack setup checklist
* ☐ Set up a Python virtual environment, install Cognee, and run cognee-cli demo.
* ☐ Add one provider configuration to .env and pass the Cognee success check (load, quit, ask).
* ☐ Install the Entire CLI from entire.com and run entire login.
* ☐ Install and sign in to a supported coding agent (Claude Code, Codex, Cursor, Copilot CLI, OpenCode or similar).
* ☐ Create your team repo from the starter repo, install the Entire GitHub App, mirror it, clone it with entire repo clone, and run entire enable before your first coding-agent change.
* ☐ Make, push and open one checkpoint in the first 15 minutes of hacking.
What to submit (by 4:30 PM PST)
* Working prototype: A live URL or a local demo ready to present on stage.
* Source code: A public GitHub repo, mirrored on Entire, with checkpoints pushed. Sample data only.
* Project summary: The problem solved, the track, your data sources and Cognee datasets, how the agent uses memory at runtime, how you used Entire, and any bonus criteria implemented.
* Checkpoint highlight: The ID of the decision checkpoint from your demo, so judges can run entire checkpoint explain on it.
* Pitch deck or demo video: Optional, recommended if you reach the Top 5.
Loft policy: All guests must be 18+ and show a valid physical government-issued photo ID at check-in. Scooters and bikes are not permitted, and there is no on-site parking.