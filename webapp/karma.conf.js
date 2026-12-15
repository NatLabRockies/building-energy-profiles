// Karma configuration file, see link for more information
// https://karma-runner.github.io/1.0/config/configuration-file.html

module.exports = function (config) {
  config.set({
    basePath: '',
    frameworks: ['jasmine'],
    plugins: [
      require('karma-jasmine'),
      require('karma-chrome-launcher'),
      require('karma-jasmine-html-reporter'),
      require('karma-coverage'),
    ],
    client: {
      jasmine: {
        // you can add configuration options for Jasmine here
        // the possible options are listed at https://jasmine.github.io/api/edge/Configuration.html
        // for example, you can disable the random execution with `random: false`
        // or set a specific seed with `seed: 4321`
      },
    },
    jasmineHtmlReporter: {
      suppressAll: true // removes the duplicated traces
    },
    coverageReporter: {
      dir: require('path').join(__dirname, './coverage/webapp'),
      subdir: '.',
      reporters: [
        { type: 'html' },
        { type: 'text-summary' }
      ]
    },
    reporters: ['progress', 'kjhtml'],
    browsers: ['Chrome'],
    customLaunchers: {
      // Headless Chrome with software WebGL (SwiftShader), so the 3D model viewer's specs can create a
      // WebGL context on machines and CI runners without a GPU.
      ChromeHeadlessWebGL: {
        base: 'ChromeHeadless',
        flags: [
          '--enable-unsafe-swiftshader',
          '--use-angle=swiftshader',
          // GitHub's Ubuntu 24.04 runners block the unprivileged user namespaces Chrome's sandbox needs.
          ...(process.env['CI'] ? ['--no-sandbox'] : []),
        ],
      },
    },
    restartOnFileChange: true
  });
};
