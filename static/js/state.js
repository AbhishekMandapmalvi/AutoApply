/* ═══════════════════════════════════════════════════════════════
   STATE
   ═══════════════════════════════════════════════════════════════ */

export const state = {
  currentScreen: 'dashboard',
  wizardStep: 0,
  wizardData: { profile: {}, preferences: {}, resume_file: null },
  tagInputs: {},            // id -> string[]
  appPage: 1,
  appPageSize: 15,
  searchTimeout: null,
};
