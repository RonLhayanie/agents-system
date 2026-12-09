# Knowledge library

One folder per agent (knowledge/strategist/, knowledge/critic/, ...).
Every .md file in an agent's folder is added to that agent's context before it answers.

Put here things the agent should know that are not in the model's training:
- Israeli market facts with sources (prices, regulations, competitors).
- Results of ideas Ron validated or killed, and why.
- Examples of answers Ron considered excellent.

Keep files short and factual. Total per agent is capped (see engine/agent.py); the newest files win if over the cap.
