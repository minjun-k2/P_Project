const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);

// Keep bundling within the memory budget of the 4 GB development VM.
config.maxWorkers = 1;

module.exports = config;
