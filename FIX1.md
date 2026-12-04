# Fix 1: agent behaviour (from your Gemini test chat). Unzip over technova-core, no new packages.

  Expand-Archive technova-fix1.zip -DestinationPath . -Force
  docker compose up -d --build backend frontend      (add -f docker-compose.prod.yml on the VPS)

Fixed:
1. Agents saw each earlier chat message cut to 400 characters, so Edith "saw" Jarvis's code ending at "<titl" and kept
   rejecting it. Context now carries up to 8,000 chars per message (24,000 total) and says so honestly if anything is shortened.
2. Friday pretended to create tasks and dispatch Jarvis in plain chat ("Handing off to Jarvis") because she copied the format of
   earlier pipeline messages. All agents now know exactly what they can and cannot do and never claim actions they did not take.
3. Agents kept saying "I cannot access repositories or deploy yet" (outdated). They now know the real flow:
   /task, GitHub tab, Tasks tab merge, Deployments tab, Approvals tab.
4. "@All hello" started the whole build pipeline and created a junk task. Now @All just asks all three agents;
   ONLY "/task <goal>" starts the pipeline.
5. Edith's roleplay ("*adjusts glasses*") removed: plain professional tone for all agents.
6. Gemini "503 high demand" killed the turn. Overloaded or rate-limited providers (429/500/502/503/504) are now retried twice
   with backoff. Auth/bad-request errors are not retried.
7. Output cut off by the token limit is now flagged in the message instead of looking like a complete answer.
   Gemini gets double the output budget because its internal "thinking" tokens count against it.
8. Jarvis, when working in a repo, now adds a Dockerfile for deployable sites/apps (static: nginx-unprivileged on 8080).
