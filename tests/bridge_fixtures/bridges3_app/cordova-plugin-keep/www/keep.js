var exec = require('cordova/exec');

var SERVICE = 'Keep';
var ACTION = 'listen';

exports.listen = function (ok, fail) {
  exec(ok, fail, SERVICE, ACTION, []);
};
