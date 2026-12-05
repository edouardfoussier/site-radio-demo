# Can we take this power line out for two hours?

Read the six paragraphs aloud. The italic lines are camera directions. Leave a beat on each gauge so the viewer can read it.

### 0:00–0:22 · A maintenance request

*Open the 3D operator console on line 19. Keep the requested line and the two-hour window in view.*

A maintenance crew wants to take line nineteen out for two hours. You're the operator. The grid looks fine right now. But opening a line sends power along other paths. Which line will carry that extra load, and can it handle the evening peak?

### 0:22–1:04 · Can we see a peak coming?

*Open Results and architecture. Show the COAST demand chart, then hold on the error and false-alarm rows.*

We started with real hourly electricity demand from coastal Texas. For six days in July, we hid each next reading and asked Timestral to predict it from the previous eight days. We also tried a rule anyone at the desk could use. Take the latest meter reading and carry it forward one hour. Across a hundred and forty-four forecasts, that rule missed by six hundred and twenty-eight megawatts on average. Timestral missed by a hundred and twelve. It picked up forty-three of the forty-four high-demand hours and raised no false alarms in those six days.

### 1:04–1:26 · Where will the power go?

*Return to the console. Frame line 19 and its neighbors.*

Demand tells us when pressure is building. To see where it goes, we use Grid2Op, a separate simulated network with fourteen substations and twenty lines. Timestral forecasts demand and generation. Grid2Op uses those numbers to calculate how much current each remaining line would carry during the work.

### 1:26–2:06 · Why line 19 stays in service

*Show the two gauges and line 9. Frame the Mistral recommendation. Cut to the recorded line 19 replay.*

<!-- case14-line-19 -->
Look at line nineteen. If demand and generation stay at their latest readings, the busiest line reaches ninety-five and a half percent of its limit. That would give the crew a green light. With Timestral, line nine lights up. Its projected load reaches a hundred and thirty-nine percent. Mistral Large 4 recommends postponing the work, and line nineteen stays in service. We can check that decision afterward. When we replayed the proposed outage with the readings that followed, line nine reached a hundred and thirty-nine percent of its limit.
<!-- /case14-line -->

### 2:06–2:33 · Why line 12 can go ahead

*Switch to the recorded line 12 run. Show 81.1% forecast, the operator’s approval and 92.2% measured in the simulator.*

<!-- case14-line-12 -->
Now take line twelve. The forecast peak is eighty-one percent. The operator approves the work, and only then does the simulator open the line. The measured peak is ninety-two percent. Timestral underestimated the peak here. We can see by how much, and verify that the grid stayed within its limit throughout the two hours.
<!-- /case14-line -->

### 2:33–3:00 · What the next shift can verify

*Open the Langfuse trace from the line 12 replay. Point to assess_outage, human-approval, then simulate-approved-outage. End on the map.*

The next shift can open this run from ClickHouse. In Langfuse, you can follow the assessment, the agent's advice and the operator's approval. See that two-minute step? That's how long the run waited for a person. The simulation starts after they say yes. The next operator can see which work went ahead, which work waited, and why.

---

**Presenter notes** (off camera)

- The recorded line 19 gauges read 95.5% for persistence and 138.9% for Timestral. The hypothetical outage replay reached 138.6%. The line stayed in service in the recorded decision.
- If asked why we chose persistence, it is the simplest forecast an operator can reproduce. On the same 144 COAST targets, we also checked the reading at the same hour the previous day. Its mean absolute error was 681.71 MW, compared with 627.58 MW for persistence and 112.04 MW for Timestral. This extra comparison uses the archived readings in `meter.json`.
- For a question about false alarms, show the 20-line Grid2Op backtest. On one shared window, the stress scenario flagged all 11 unsafe outages and would have postponed one of the nine safe outages. Both the median and persistence flagged 10 of 11 with zero unnecessary postponements. The two filmed requests use their own windows.
- In the archived line 12 trace, `reviewer_approved` records the review model's assessment of the recommendation. The operator's approval is a separate step. `outage_call_correct` compares the go/no-go recommendation with the held-out simulation. The 2 min 12 s total includes 2 min 01 s waiting for human approval. The assessment tool took 1.18 s. [Open the recorded trace](https://cloud.langfuse.com/project/cmxacur390aqxad0j545yb8p0/traces/fafe003acad9bb2c3f7c912301e9c189)
