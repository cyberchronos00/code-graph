#import <React/RCTViewManager.h>
#import <React/RCTEventEmitter.h>

@interface ColorBoxManager : RCTViewManager
@end

@implementation ColorBoxManager

RCT_EXPORT_MODULE(ColorBox)

RCT_EXPORT_VIEW_PROPERTY(color, NSString)

- (UIView *)view
{
  return [UIView new];
}

- (void)notifyRoute
{
  [self sendNamed:@"AudioRouteChanged"];
}

- (void)sendNamed:(NSString *)eventName
{
  [self sendEventWithName:eventName body:nil];
}

@end
