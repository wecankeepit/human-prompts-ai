/** The shared prompt box at the foot of the example. */
import { startSite } from './wikiware/site.js';
import { BLOOMWINNOW } from './wikiware/account.js';

startSite({
  name: 'human-prompts-ai',
  server: '@SERVER@',
  gateway: BLOOMWINNOW,
  tab: BLOOMWINNOW.tab,
  story: 'story.json',
  protect: ['#about'],
  suggestions: ['What did this person work on over the year?', 'How do you tell a typed prompt from one a machine wrote?', 'Make the prompts larger'],
});
