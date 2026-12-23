import React from 'react';
import { requireNativeComponent } from 'react-native';
import codegenNativeComponent from 'react-native/Libraries/Utilities/codegenNativeComponent';

const ColorBox = requireNativeComponent('ColorBox');
const CodegenBox = codegenNativeComponent('CodegenBox');

export function Boxes() {
  return (
    <>
      <ColorBox color="red" />
      <CodegenBox tint="blue" />
    </>
  );
}
