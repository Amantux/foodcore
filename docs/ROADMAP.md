# Roadmap

Read this before proposing work. It says what FoodCore is for, what does not
belong here, and what is wanted next. The open
[issues](https://github.com/Amantux/foodcore/issues) are the backlog; this page
explains the order.

## What FoodCore is

The shared engine that Edibl (groceries) and myMeal (recipes) both use to answer
questions about food: what a cup of it weighs, what allergens it contains, which
diets it fits, what nutrition it has. It is a Python library. It is good when
both apps give the same, correct, explainable answer, and refuse when they
cannot.

## Does an idea belong here?

It does if **every** answer is yes:

1. Is it a fact or a rule about food, true in any household?
2. Would both apps use it, or could they?
3. Can each answer name a source, or honestly refuse?
4. Does it work with no network, no stored user data and no new dependency?

## Not here

- **The food diary is parked.** No logging meals, favourites, digests, streaks,
  entry editing, undo, or diary export and import. The code is kept on the
  `diary-preserved` branch. Do not suggest it, or parts of it, again.
- **Anything about one household's data**: pantry stock, meal plans, shopping
  lists, accounts, settings. That is Edibl or myMeal.
- **Screens, services and servers.** No UI, HTTP API, container or database
  server. The command line tool is for building and checking datasets.
- **Numbers from memory.** A value without a source is refused, not estimated.

## Themes, in order

**1. Know how good it is, and do not break the apps.** Everything else is easier
to judge once these exist.
#57 coverage scoreboard · #59 run both apps' tests · #62 keto misses barley ·
#61 list foods publicly · #60 one dataset loader · #63 decide the parked PRs

**2. Answer more of what people really cook.**
#66 foods USDA lacks · #64 one unit system · #65 regional cups and pints ·
#73 what size is an egg

**3. Fit the household, and explain the answer.**
#67 a household's own measurement wins · #68 explain an answer in one sentence

**4. New kinds of question.** Each needs a decision or an experiment first.
#69 substitutions · #70 yield and cooking changes · #71 packaged products ·
#72 other languages

## What a good change looks like

- It improves the scoreboard (#57), or fixes a wrong answer with a test that
  failed before.
- It never turns a refusal into a guess. **Confidently wrong is worse than no
  answer**, most of all for allergens.
- It is small, and says which app benefits and how.
- If an answer changes for existing callers, the pull request lists which ones.
