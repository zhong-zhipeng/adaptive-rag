const path = require("path");
const { packager } = require("@electron/packager");

packager({
  dir: __dirname,
  name: "AdaptiveRAGNative",
  appVersion: "1.0.0",
  platform: "darwin",
  arch: "arm64",
  out: path.join(__dirname, "..", ".build-native"),
  overwrite: true,
  prune: true,
  ignore: [/(^|\/)README(\.md)?$/i, /(^|\/)LICENSE(\.md)?$/i, /(^|\/)CHANGELOG(\.md)?$/i]
})
  .then((paths) => console.log(paths.join("\n")))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
