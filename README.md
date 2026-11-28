<h1 align="center">Batatis</h1>

**Batatis helps builders in Calgary and Edmonton prepare a complete building-code variance application, and shows Safety Codes Officers what an application is missing. It finds the code articles that apply, fills in what the code says about them, and drafts the statements the form asks for. The builder checks the work. Batatis never says a design is safe; engineers and the officer decide.**

Built by a team of 3 at the Edmonton Unlimited hackathon (Alberta Building Codes Challenge), October to November 2026.

## Watch it

<p align="center"><a href="docs/readme/batatis-demo.mp4"><img src="docs/readme/batatis-demo-thumbnail.jpg" alt="Play the Batatis demo video (4 minutes 19 seconds)" width="720"></a><br><em>Click to play the 4-minute demo.</em></p>

<details>
<summary>The same journey as a short recording</summary>

<p align="center"><img src="docs/readme/demo.gif" alt="Alex Builder sends a variance application, then Jordan Officer reviews it and writes back" width="720"></p>

Alex Builder sends a soffit variance for a house in Edmonton. You see the application, the questions, and settings. Jordan Officer reviews it for Edmonton, opens it from the queue, and writes to Alex. Alex opens that message. The words in the application are a sample.

</details>

## Try it

You need a Mac, Windows or Linux computer with [Git](https://git-scm.com/downloads), Python 3.12, and Node.js 22.12 or newer. Open a terminal and run:

```sh
git clone https://github.com/simplythatguy/batatis.git
cd batatis
```

Then follow [Get started](docs/DEVELOPERS.md#get-started) to install the project and build the code database. It also has a prompt you can paste into an AI coding agent to do the setup for you. When it is set up, start Batatis with:

```sh
scripts/local-app.sh start
```

Batatis opens at http://localhost:3000. It runs without any API key. An Anthropic key, with `BATATIS_LIVE=1`, turns on the AI steps: reading, drafting, and ranking code articles. To stop it, run `scripts/local-app.sh stop`.

## Who it is for

- **Applicants.** Manufacturers, homebuilders, and general contractors who want to build something the code doesn't describe, such as a new product or a different design.
- **Safety Codes Officers.** The people who review those applications for the city.

### What a variance is

Every new building in Alberta has to follow the building code: safety rules so that buildings don't collapse, catch fire easily, or trap people inside. A builder who wants to do something the rules don't describe can still ask. First they apply for a variance: permission to meet a rule's purpose in a different way. They have to prove the different way is at least as safe.

Here is an example. The code requires at least two exits from every floor of a larger building, so people can still get out if fire or smoke blocks one staircase. Say you design a four-storey apartment building with only one staircase. Your application has to show six things:

| The application shows | In the staircase example |
| --- | --- |
| Which rule you aren't following, and what it is for | Sentence 3.4.2.1.(1) of the National Building Code, 2023 Alberta Edition, requires two exits so people can escape, and firefighters can get in, when one exit is blocked |
| Why you want a different design | One staircase leaves room for more homes on a small lot |
| What could go wrong | Smoke fills the only staircase |
| What you add to keep people as safe | Sprinklers throughout, and a staircase built to keep smoke out |
| What your plan depends on | The sprinklers are maintained and always working |
| Proof | A fire engineer's report showing that everyone can get out in time |

A Safety Codes Officer then reviews the application and decides.

### Why it matters

<p align="center"><img src="docs/readme/current-process.png" alt="A builder prepares the variance application alone, an officer checks it by hand, and missing items send it back for another round, weeks to months each time." width="720"></p>

Today the builder prepares the application alone. They find the code articles, look up what each one is meant to achieve, explain the risks and safeguards, and choose the evidence. An officer checks it by hand. According to the challenge organizers, most first submissions fail because they are incomplete, and each round back and forth adds weeks.

This happens a lot. Alberta varied 3,088 building-code articles from January to June 2026 alone, and the province has 2,317 certified Safety Codes Officers. We estimate that one extra round on a custom application costs about C$3,600, most of it the builder's cost of waiting.

<details>
<summary>Sources</summary>

[Safety Codes Council Data Hub](https://www.safetycodes.ab.ca/data-hub/variance-data/) (3,088 articles varied, January to June 2026); [Council Annual Report 2025](https://ebs.safetycodes.ab.ca/documents/webdocs/SR/Annual%20Report%202025%20Final.pdf) (2,317 certified officers, 433 organizations that enforce safety codes); our [cost model](docs/research/2026-10-28-bakeoff/cost-model.md) (C$3,600 per extra round, an estimate). More figures are in [Background figures](docs/DEVELOPERS.md#background-figures).

</details>

## How it works

<p align="center"><img src="docs/readme/solution.png" alt="The applicant describes the project, answers questions, confirms the code articles, gets Section C filled in, reviews the drafted case, plans the evidence, and submits. The officer picks it up, reviews it, and accepts it or returns it with a message." width="720"></p>

### 1. Describe the project

Write it in your own words, or drop in PDFs. Batatis reads facts such as the owner and the address, and shows where each one came from. It then asks only for what is still missing, one question at a time.

<p align="center"><img src="docs/design/journey/demo/1-understood.png" alt="The Here's what I understood screen: storeys, use, address, owner and other facts, each with the page of the plans it came from." width="560"></p>

### 2. Batatis works out which application you need

A design that follows the code as written needs evidence only. A design that departs from it needs a variance. For the articles varied most often, a coded rule checks your numbers first. If Batatis can't tell, it stops and names the missing fact. It never guesses.

<p align="center"><img src="docs/readme/which-path.png" alt="Describe the project, then the checks find one of five results: another code, follows, departs, rule does not apply, or not sure." width="560"></p>

### 3. Batatis does the code work, and you check it

It finds and ranks the code articles, and each one quotes the code word for word. It fills in Section C, the purpose of each article, from the code's own tables. For a variance, it drafts the six statements on one screen, each claim with the words it came from. You accept, reject, or rewrite each one. Batatis also flags when an engineer or another professional is required.

### 4. The officer sees what is missing

For a project in Calgary or Edmonton, you submit the official form. The officer picks it up from a queue and reads it with its missing items and code checks beside it. They accept it as administratively complete, return it with a message, or refuse it.

<p align="center"><img src="docs/demo/officer-review-2-open.png" alt="An officer's review screen listing ten things to ask the applicant for, grouped by section of the form." width="560"></p>

## How Batatis stays honest

Batatis uses AI for reading and drafting, and plain coded rules for anything that must be right.

- **Coded rules decide first.** For the articles varied most often, a coded check settles whether a design follows the code, before any AI model is asked. If nothing decides, Batatis stops and names the missing fact.
- **Every code article must be quoted.** An AI pick that can't quote the code word for word is thrown out. This rejected 5 of 236 AI picks in our test, and no made-up article reached the screen.
- **Section C is looked up.** It never comes from a person or a model.
- **A wording filter.** It removes sentences Batatis wrote that say a design complies, is safe, or is approved.

Batatis checks that an application is complete. It never says a design is safe; engineers and the officer decide.

## What we tested

We tested Batatis on 64 real records that the Government of Alberta and the cities published: variances, code interpretations, appeal decisions, and city bulletins. We rewrote each one the way an applicant would describe the project, and took the article numbers out. The answer key is the article the regulator actually cited.

| On the 64 real records | Result |
| --- | --- |
| The first code article Batatis shows is one the regulator cited | 54 of 64, against 26 without AI |
| A cited article is among the first three | 58 of 64, against 32 without AI |
| Made-up code articles shown to the applicant | 0 |
| Grade of a first-time applicant's finished application | 5.6 out of 10, against 3.4 with our earlier flow and 2.0 with the official flowchart asked as a form |

<p align="center"><img src="docs/readme/workflow-results.png" alt="Grade against applicant time for five workflows. For a first-time applicant, the chosen workflow scores 5.6, against 2.0 for the official flowchart asked as a form. For an expert with the code book, 7.5 against 4.9." width="600"></p>

- **How the grade was given.** An AI grader scored each finished application out of 10 without knowing which workflow wrote it. Simulated applicants filled in the forms.
- **Not yet tested:** no Safety Codes Officer has graded a Batatis application, and no officer has tried a real one.
- **Scope:** Batatis prepares final applications only for Calgary and Edmonton, whose own steps we checked. For anywhere else, it says so and keeps your draft.

The method and every number are in [Why this workflow](docs/DEVELOPERS.md#why-this-workflow) and the [workflow bakeoff](experiments/workflow-bakeoff-v2/README.md).

## What happens to your information

- **Before any text goes to an AI service,** Batatis removes the names, contact details, and addresses it recognizes.
- **AI services.** Reading, drafting, and ranking send text to Anthropic's Claude models. Voice uses Grok from xAI.
- **Where applications live.** In a database on your computer, or in PostgreSQL on Neon when the app is hosted.
- **Applications and their files** are deleted 7 days after they are created.
- **AI steps are off** unless a key is set, and a hosted site also asks for an access code. A daily spend cap, US$5 by default, stops AI calls when it is reached.

## What's next

- Run the 64-record test again on the app's own flow, end to end.
- Have Safety Codes Officers grade real applications, and test the whole workflow with real applicants and officers.
- Register decided variances in the Council's Orders and Variances Portal, which becomes mandatory on December 1, 2026.
- Turn on more offices, starting with places that publish their own variance steps, such as Lethbridge, Medicine Hat, Rocky View County, Airdrie, and Chestermere. Then other provinces.

The full list is in [What's next](docs/DEVELOPERS.md#whats-next).

## For developers

Start with the [developer guide](docs/DEVELOPERS.md). It covers setup, every feature, how each step runs, the costs, the folder structure, how to open a pull request, and the rules for AI agents. AI agents should read [`AGENTS.md`](AGENTS.md) first.

## License

Copyright (c) 2026 the Batatis team. You may read and run this code for personal, educational, and evaluation use. Commercial use is not allowed without written permission. See [`LICENSE.md`](LICENSE.md).
